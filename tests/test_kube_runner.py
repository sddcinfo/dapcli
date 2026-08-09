"""Functional tests for :mod:`dap.kube.runner`.

The runner-proxy wraps subprocess.run with SSH+incus argv quoting.
That quoting is load-bearing: without it, kubectl flags get consumed
by bash itself instead of the wrapped kubectl invocation. These tests
patch the module-local ``subprocess`` symbol so the autouse
subprocess-block fixture does not fire, and verify the constructed
argv against expected substrings.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from dap.errors import DapError
from dap.kube.runner import (
    RunnerConfig,
    kubectl_in_runner,
    port_forward,
    run_in_runner,
    runner_curl,
)

CFG = RunnerConfig(ssh_host="user@mgmt.example.com", ssh_key="/dev/null", vm_name="dap-runner")


class _FakeSubprocess:
    """A drop-in for ``subprocess`` that records calls and replays canned output."""

    def __init__(self, canned_output: list[tuple[int, str, str]] | None = None):
        self.calls: list[dict] = []
        self.canned = list(canned_output or [(0, "", "")])

    def run(self, argv, *, capture_output=False, text=False, timeout=None, **kw):
        self.calls.append(
            {
                "argv": argv,
                "capture_output": capture_output,
                "text": text,
                "timeout": timeout,
                "kwargs": kw,
            }
        )
        rc, out, err = self.canned.pop(0) if self.canned else (0, "", "")
        return SimpleNamespace(returncode=rc, stdout=out, stderr=err)


def test_run_in_runner_quotes_payload_so_bash_does_not_eat_flags() -> None:
    fake = _FakeSubprocess([(0, "ok", "")])
    with patch("dap.kube.runner.subprocess", fake):
        rc, out, err = run_in_runner("kubectl -n foo get pods --no-headers", config=CFG)
    assert rc == 0 and out == "ok"
    assert len(fake.calls) == 1
    argv = fake.calls[0]["argv"]
    assert argv[0] == "ssh"
    # SSH key and host are passed correctly.
    assert "/dev/null" in argv
    assert "user@mgmt.example.com" in argv
    # The remote payload is the last element; it must be a single
    # shlex-quoted string so bash receives the whole kubectl invocation.
    remote = argv[-1]
    assert remote.startswith("incus exec dap-runner -- bash -lc ")
    # The kubectl command is inside single quotes; bash sees it as ONE arg.
    assert "'kubectl -n foo get pods --no-headers'" in remote


def test_kubectl_in_runner_builds_correct_kubectl_argv() -> None:
    fake = _FakeSubprocess([(0, "", "")])
    with patch("dap.kube.runner.subprocess", fake):
        kubectl_in_runner(["-n", "dapp", "get", "secret", "foo"], config=CFG)
    remote = fake.calls[0]["argv"][-1]
    assert "kubectl -n dapp get secret foo" in remote
    # The whole kubectl command must be one shlex-quoted argument:
    assert "'kubectl -n dapp get secret foo'" in remote


def test_runner_curl_parses_http_status_trailer() -> None:
    fake = _FakeSubprocess([(0, "first line\nsecond line\nHTTP=204\n", "")])
    with patch("dap.kube.runner.subprocess", fake):
        status, body = runner_curl("https://example.com/", runner_config=CFG)
    assert status == 204
    assert body == "first line\nsecond line"


def test_runner_curl_returns_minus_one_when_no_status_line() -> None:
    fake = _FakeSubprocess([(0, "no trailer here\n", "")])
    with patch("dap.kube.runner.subprocess", fake):
        status, body = runner_curl("https://example.com/", runner_config=CFG)
    assert status == -1
    assert "no trailer" in body


def test_port_forward_yields_local_port_and_kills_pid_on_exit() -> None:
    fake = _FakeSubprocess(
        [
            (0, "READY-12345\n", ""),  # startup: prints READY-<pid>
            (0, "", ""),  # teardown: kill <pid>
        ]
    )
    with patch("dap.kube.runner.subprocess", fake):
        with port_forward("dapp", "some-pod", 18080, 8080, config=CFG) as port:
            assert port == 18080
    # Teardown call sent the right kill command.
    teardown = fake.calls[-1]["argv"][-1]
    assert "kill 12345" in teardown


def test_port_forward_raises_when_startup_fails() -> None:
    fake = _FakeSubprocess([(1, "", "permission denied")])
    with patch("dap.kube.runner.subprocess", fake), pytest.raises(DapError, match="port-forward failed"):
        with port_forward("dapp", "some-pod", 18080, 8080, config=CFG):
            pass
