"""Hermetic-test fixtures.

Two autouse session-scope fixtures fire for every test:

1. **Network block.** Patches ``socket.socket.connect`` so any
   in-process attempt to open a TCP connection raises ``pytest.fail``.
   Catches pure-Python code that forgot a mock.
2. **Subprocess block with `git` carveout.** Patches
   ``subprocess.run`` / ``Popen`` / ``check_output`` so that the only
   subprocess invocations allowed during tests are ``git`` calls.
   The hygiene scanner relies on ``git ls-files`` against the repo
   root to enumerate the tracked file set, and the self-test file
   legitimately initialises throwaway repos under ``tmp_path`` to
   prove the scanner works. ``git`` is read-only for the operations
   in use (``ls-files``, ``init``, ``add``, ``commit``) and never
   hits the network, so allowing the binary by name is the cleanest
   line to draw. The vendored file-size ceiling test
   (``tests/test_file_ceiling.py``) runs the in-repo, stdlib-only
   ``tools/check_file_ceiling.py`` as a subprocess; that checker is
   offline (it shells out only to ``git ls-files``), so a Python
   invocation of that specific in-repo script is allowed too. Any
   other non-``git`` subprocess raises ``pytest.fail``.

The hermeticity claim is therefore:

  > no in-process socket connections, and no subprocess invocations
  > other than ``git`` operations against test-provided temporary
  > directories.

Tests that exercise the runner-proxy (``dap.kube.runner``) opt in to
mocked subprocess by patching ``dap.kube.runner.subprocess`` directly
inside the test function.
"""

from __future__ import annotations

import socket
import subprocess
import sys
from pathlib import Path

import pytest

# The vendored ceiling test runs this exact in-repo, offline checker
# (it only shells out to ``git ls-files``); allow a Python invocation of it.
_CEILING_CHECKER = str(Path(__file__).resolve().parent.parent / "tools" / "check_file_ceiling.py")
# The vendored prose-hygiene test runs this exact in-repo checker the same way
# (it only shells out to ``git ls-files``); allow a Python invocation of it.
_PROSE_CHECKER = str(Path(__file__).resolve().parent.parent / "tools" / "check_prose_hygiene.py")


@pytest.fixture(autouse=True, scope="session")
def _block_socket_connect():
    original = socket.socket.connect

    def _refuse(self, *args, **kwargs):
        pytest.fail(
            "in-process socket use during test (no mock attached). "
            "Patch httpx.Client / dap.<module>.httpx.Client in the test."
        )

    socket.socket.connect = _refuse  # type: ignore[method-assign]
    try:
        yield
    finally:
        socket.socket.connect = original  # type: ignore[method-assign]


@pytest.fixture(autouse=True)
def _block_subprocess(monkeypatch):
    """Block subprocess except for `git` invocations."""
    real_run = subprocess.run
    real_popen = subprocess.Popen
    real_check_output = subprocess.check_output

    def _is_allowed_git_call(args, kwargs):
        argv = args[0] if args else kwargs.get("args")
        if not argv:
            return False
        if isinstance(argv, str):
            return argv.startswith("git ")
        if isinstance(argv, (list, tuple)) and argv and argv[0] == "git":
            return True
        return False

    def _is_allowed_checker_call(args, kwargs):
        argv = args[0] if args else kwargs.get("args")
        if isinstance(argv, (list, tuple)) and len(argv) >= 2:
            return argv[0] == sys.executable and str(argv[1]) in (_CEILING_CHECKER, _PROSE_CHECKER)
        return False

    def _wrapped_run(*args, **kwargs):
        if _is_allowed_git_call(args, kwargs) or _is_allowed_checker_call(args, kwargs):
            return real_run(*args, **kwargs)
        pytest.fail(
            f"subprocess.run used during test without an explicit mock. args={args!r} cwd={kwargs.get('cwd')!r}"
        )

    def _wrapped_popen(*args, **kwargs):
        if _is_allowed_git_call(args, kwargs) or _is_allowed_checker_call(args, kwargs):
            return real_popen(*args, **kwargs)
        pytest.fail("subprocess.Popen used during test without an explicit mock.")

    def _wrapped_check_output(*args, **kwargs):
        if _is_allowed_git_call(args, kwargs):
            return real_check_output(*args, **kwargs)
        pytest.fail("subprocess.check_output used during test without an explicit mock.")

    monkeypatch.setattr(subprocess, "run", _wrapped_run)
    monkeypatch.setattr(subprocess, "Popen", _wrapped_popen)
    monkeypatch.setattr(subprocess, "check_output", _wrapped_check_output)
    yield
