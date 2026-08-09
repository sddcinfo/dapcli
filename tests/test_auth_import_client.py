"""Hermetic tests for :mod:`dap.auth.import_client`.

The auth-client import path produces the same on-disk shape as
`bootstrap-service-account` so the existing auth resolver picks it
up unchanged. Locks in three properties: (1) the secret never lands
on argv, (2) the file is mode 0600 from inception via O_CREAT|O_EXCL,
(3) the resulting JSON shape matches `BootstrapResult`.
"""

from __future__ import annotations

import json
import stat
from pathlib import Path
from unittest.mock import patch

import click
import pytest
from click.testing import CliRunner

from dap.auth.import_client import _atomic_write, register
from dap.config import ClusterConfig

CFG = ClusterConfig(
    name="ut",
    portal_url="https://dap-portal.example.com",
    orchestrator_url="https://dap-orchestrator.example.com",
    realm="00000000-0000-0000-0000-000000000001",
    org_id="00000000-0000-0000-0000-000000000001",
)


# The secret-input contract (stdin / file / interactive prompt /
# argv-rejection / env-var-rejection) is covered exhaustively in
# tests/test_secret_input.py against the shared helper. This file
# only locks in the CLI wrapper-specific behaviour: persistence
# shape, file mode, atomic write, no-secret-in-stdout.


def test_atomic_write_creates_mode_0600_file(tmp_path: Path) -> None:
    target = tmp_path / "sub" / "api-client.json"
    _atomic_write(target, '{"hello":"world"}\n')
    # Mode is 0600 (owner read/write only).
    mode = stat.S_IMODE(target.stat().st_mode)
    assert mode == 0o600, f"file mode must be 0600; got {oct(mode)}"
    # Parent dir is 0700.
    parent_mode = stat.S_IMODE(target.parent.stat().st_mode)
    assert parent_mode == 0o700, f"parent dir must be 0700; got {oct(parent_mode)}"


def test_atomic_write_cleans_tmp_on_failure(tmp_path: Path) -> None:
    """If the os.replace fails the .tmp file must not survive."""
    target = tmp_path / "api-client.json"
    tmp = target.with_suffix(target.suffix + ".tmp")

    def fail_replace(*a, **kw):
        raise OSError("simulated rename failure")

    with patch("dap.auth.import_client.os.replace", fail_replace), pytest.raises(OSError):
        _atomic_write(target, "{}")
    assert not tmp.exists(), "tmp must be cleaned up after failure"
    assert not target.exists(), "target must not exist after failure"


def test_cli_import_writes_expected_json_payload(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """End-to-end CliRunner test: command writes a BootstrapResult-shaped
    JSON to ~/.config/dap-cli/api-client.json (overridden via $HOME).

    The client_secret comes in via --client-secret-file so the test
    is hermetic and the value never appears on argv.
    """
    monkeypatch.setenv("HOME", str(tmp_path))
    secret_path = tmp_path / "client.secret"
    secret_path.write_text("test-secret-value\n")

    # Stub load_config so the test does not need a config file.
    def fake_load_config():
        return CFG

    with patch("dap.auth.import_client.load_config", fake_load_config):

        @click.group()
        def auth() -> None:
            pass

        register(auth)
        runner = CliRunner()
        result = runner.invoke(
            auth,
            [
                "import-client-credentials",
                "--client-id",
                "00000000-0000-0000-0000-000000000099",
                "--client-secret-file",
                str(secret_path),
            ],
        )
    assert result.exit_code == 0, result.output

    written = tmp_path / ".config" / "dap-cli" / "api-client.json"
    data = json.loads(written.read_text())
    assert data["cluster"] == "ut"
    assert data["client_id"] == "00000000-0000-0000-0000-000000000099"
    assert data["client_secret"] == "test-secret-value"
    assert data["role_id"] == ""
    assert data["role_name"] == "Administrator"
    # The secret MUST NOT appear in CLI output.
    assert "test-secret-value" not in result.output


def test_cli_import_no_secret_flag_no_tty_errors() -> None:
    """Without --client-secret-stdin or --client-secret-file, and
    with non-TTY stdin (CI), the call MUST error with an actionable
    message instead of deadlocking on the prompt.
    """

    def fake_load_config():
        return CFG

    with patch("dap.auth.import_client.load_config", fake_load_config):

        @click.group()
        def auth() -> None:
            pass

        register(auth)
        runner = CliRunner()
        result = runner.invoke(
            auth,
            [
                "import-client-credentials",
                "--client-id",
                "00000000-0000-0000-0000-000000000099",
            ],
        )
    assert result.exit_code != 0
    assert "stdin is not a TTY" in result.output or "client_secret channel" in result.output


def test_cli_import_secret_NEVER_accepted_on_argv() -> None:
    """The CLI has no --client-secret flag; argv is exposed via /proc."""

    def fake_load_config():
        return CFG

    with patch("dap.auth.import_client.load_config", fake_load_config):

        @click.group()
        def auth() -> None:
            pass

        register(auth)
        runner = CliRunner()
        result = runner.invoke(
            auth,
            [
                "import-client-credentials",
                "--client-id",
                "00000000-0000-0000-0000-000000000099",
                "--client-secret",
                "should-not-work",
            ],
        )
    assert result.exit_code != 0
    assert "no such option" in result.output.lower() or "--client-secret" in result.output
