"""Shared secret-input helper.

Every CLI command that needs a secret from the operator uses this
helper so the three accepted channels are identical across the tree:

1. **Interactive prompt (default, when stdin is a TTY).** Read via
   ``click.prompt(..., hide_input=True)`` so the value never lands
   in argv, env, shell history, or any captured log.
2. ``--<name>-stdin`` (caller-controlled flag) -- pipe the value
   into the process's stdin. Suitable for scripts.
3. ``--<name>-file PATH`` (caller-controlled flag) -- read the value
   from a file (whitespace trimmed).

The deliberately-absent channels:

- Plaintext on argv (e.g. ``--client-secret <value>``) is rejected
  because ``/proc/<pid>/cmdline`` is world-readable on Linux.
- Environment variables are rejected because they survive in shell
  history when set via ``export``, are inherited by every
  subprocess, and are routinely dumped by error reporters and crash
  collectors.

This module is the single source of truth for that contract -- when
a new ``dap <subcmd>`` needs a secret from the operator, it imports
``read_secret`` from here. New CLI surfaces must NOT roll their own.
"""

from __future__ import annotations

import sys
from pathlib import Path

import click

from .errors import DapError


def read_secret(
    *,
    via_stdin: bool,
    via_file: str | None,
    prompt: str,
    label: str = "secret",
) -> str:
    """Resolve a secret value from stdin, file, or interactive prompt.

    Args:
        via_stdin: ``True`` if the caller's ``--<x>-stdin`` flag is set.
        via_file: Path string from the caller's ``--<x>-file`` option
            (``None`` when not set).
        prompt: Text shown to the operator when the interactive
            hidden-input prompt fires.
        label: Operator-readable noun used in error messages
            ("secret", "client_secret", "BMC password", ...).

    Raises:
        DapError: when no channel is available (script context with
            non-TTY stdin and no ``--*-stdin`` / ``--*-file``), when
            both file + stdin are requested, when the file is missing
            or empty, or when stdin yields nothing.
    """
    if via_stdin and via_file:
        raise DapError(f"--{_kebab(label)}-stdin and --{_kebab(label)}-file are mutually exclusive.")
    if via_stdin:
        val = sys.stdin.read().rstrip("\n")
        if not val:
            raise DapError(f"no {label} read from stdin.")
        return val
    if via_file:
        path = Path(via_file)
        if not path.exists():
            raise DapError(f"--{_kebab(label)}-file {via_file!r} does not exist.")
        val = path.read_text().rstrip("\n").strip()
        if not val:
            raise DapError(f"--{_kebab(label)}-file {via_file!r} is empty.")
        return val
    if not sys.stdin.isatty():
        raise DapError(
            f"no {label} channel and stdin is not a TTY. Pipe the "
            f"value with --{_kebab(label)}-stdin, point at a file "
            f"with --{_kebab(label)}-file PATH, or run interactively "
            "to be prompted."
        )
    return click.prompt(prompt, hide_input=True, confirmation_prompt=False)


def _kebab(label: str) -> str:
    """Convert ``BMC password`` -> ``bmc-password`` for flag names."""
    return label.lower().replace("_", "-").replace(" ", "-")
