"""Hermetic tests for the shared :mod:`dap.secret_input` helper.

This file is the single source of truth for the secret-input
contract. Every CLI command that takes a secret from the operator
delegates here, so locking the helper down locks the whole tree.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from dap.errors import DapError
from dap.secret_input import _kebab, read_secret

# ----------------------------------------------------------- helpers


class _FakeStdin:
    """Stand-in for sys.stdin with controllable .read() and .isatty()."""

    def __init__(self, payload: str = "", is_tty: bool = False) -> None:
        self._payload = payload
        self._is_tty = is_tty

    def read(self) -> str:
        return self._payload

    def isatty(self) -> bool:
        return self._is_tty


# ----------------------------------------------------------- stdin path


def test_read_secret_from_stdin() -> None:
    fake = _FakeStdin(payload="value-from-stdin\n", is_tty=False)
    with patch("dap.secret_input.sys.stdin", fake):
        out = read_secret(via_stdin=True, via_file=None, prompt="p", label="secret")
    assert out == "value-from-stdin"


def test_read_secret_empty_stdin_raises() -> None:
    fake = _FakeStdin(payload="", is_tty=False)
    with patch("dap.secret_input.sys.stdin", fake):
        with pytest.raises(DapError, match="no secret read from stdin"):
            read_secret(via_stdin=True, via_file=None, prompt="p", label="secret")


# ----------------------------------------------------------- file path


def test_read_secret_from_file(tmp_path: Path) -> None:
    p = tmp_path / "s"
    p.write_text("value-from-file\n")
    out = read_secret(via_stdin=False, via_file=str(p), prompt="p", label="secret")
    assert out == "value-from-file"


def test_read_secret_file_missing(tmp_path: Path) -> None:
    with pytest.raises(DapError, match="does not exist"):
        read_secret(
            via_stdin=False,
            via_file=str(tmp_path / "missing"),
            prompt="p",
            label="secret",
        )


def test_read_secret_file_empty(tmp_path: Path) -> None:
    p = tmp_path / "empty"
    p.write_text("\n")
    with pytest.raises(DapError, match="is empty"):
        read_secret(via_stdin=False, via_file=str(p), prompt="p", label="secret")


# ----------------------------------------------------------- mutually-exclusive


def test_stdin_and_file_mutually_exclusive(tmp_path: Path) -> None:
    p = tmp_path / "s"
    p.write_text("x")
    with pytest.raises(DapError, match="mutually exclusive"):
        read_secret(via_stdin=True, via_file=str(p), prompt="p", label="secret")


# ----------------------------------------------------------- prompt path


def test_read_secret_prompts_when_tty() -> None:
    """When stdin is a TTY and no channel flag is given, the helper
    must fire a hidden-input prompt. The test patches click.prompt to
    assert the call shape without involving a real terminal.
    """
    fake = _FakeStdin(payload="", is_tty=True)
    with (
        patch("dap.secret_input.sys.stdin", fake),
        patch("dap.secret_input.click.prompt", return_value="prompted") as mock_prompt,
    ):
        out = read_secret(via_stdin=False, via_file=None, prompt="enter it", label="secret")
    assert out == "prompted"
    args, kwargs = mock_prompt.call_args
    assert args[0] == "enter it"
    assert kwargs["hide_input"] is True, "the prompt MUST hide the input from the terminal"
    assert kwargs["confirmation_prompt"] is False


def test_no_channel_no_tty_errors_actionably() -> None:
    fake = _FakeStdin(payload="", is_tty=False)
    with patch("dap.secret_input.sys.stdin", fake):
        with pytest.raises(DapError, match="stdin is not a TTY"):
            read_secret(via_stdin=False, via_file=None, prompt="p", label="secret")


# ----------------------------------------------------------- label kebab


def test_kebab_converts_underscores_and_spaces() -> None:
    assert _kebab("client_secret") == "client-secret"
    assert _kebab("BMC password") == "bmc-password"
    assert _kebab("value") == "value"


def test_error_messages_use_kebab_flag_form() -> None:
    """`label='bmc-password'` should produce `--bmc-password-stdin`
    in error messages, NOT `--bmc password-stdin` or similar.
    """
    fake = _FakeStdin(payload="", is_tty=False)
    with patch("dap.secret_input.sys.stdin", fake):
        try:
            read_secret(via_stdin=False, via_file=None, prompt="p", label="bmc-password")
        except DapError as e:
            assert "--bmc-password-stdin" in str(e)
            assert "--bmc-password-file" in str(e)
