"""CliRunner happy-paths for `dap secret ...`.

Critical contract: the secret VALUE must NEVER appear on argv.
Operators pipe it in via env (default) or stdin.
"""

from __future__ import annotations

from unittest.mock import patch

from click.testing import CliRunner

from dap.bootstrap import BootstrapResult
from dap.config import ClusterConfig
from dap.secrets import commands as sec_commands

CFG = ClusterConfig(
    name="ut",
    portal_url="https://dap-portal.example.com",
    orchestrator_url="https://dap-orchestrator.example.com",
    realm="00000000-0000-0000-0000-000000000001",
    org_id="00000000-0000-0000-0000-000000000001",
)
ADMIN = BootstrapResult(
    client_id="00000000-0000-0000-0000-000000000010",
    client_secret="plaintext-test-value",
    role_id="",
    role_name="Administrator",
    cluster="ut",
)


def _patch_auth():
    return patch.object(
        sec_commands,
        "_resolve_auth",
        lambda name: (None, ADMIN),
    )


def _patch_config():
    return patch.object(sec_commands, "load_config", lambda: CFG)


def test_secret_list_prints_metadata_only() -> None:
    rows = [
        {"key": "dap_bmc_password", "is_hidden_value": True, "visibility": "tenant"},
        {"key": "tls_ca", "is_hidden_value": False, "visibility": "tenant"},
    ]
    with _patch_auth(), _patch_config(), patch.object(sec_commands, "list_secrets", lambda *a, **kw: rows):
        runner = CliRunner()
        result = runner.invoke(sec_commands.secret, ["list"])
    assert result.exit_code == 0, result.output
    assert "dap_bmc_password" in result.output
    assert "hidden" in result.output
    assert "tls_ca" in result.output
    assert "visible" in result.output


def test_secret_put_value_NEVER_accepted_on_argv() -> None:
    """Critical contract: there is no --value flag. Argv is exposed
    via /proc/<pid>/cmdline; the CLI refuses to accept the value
    there.
    """
    with _patch_auth(), _patch_config():
        runner = CliRunner()
        result = runner.invoke(
            sec_commands.secret,
            ["put", "dap_bmc_password", "--value", "should-not-work"],
        )
    # Click rejects the unknown option before secrets/client.py runs.
    assert result.exit_code != 0
    assert "no such option" in result.output.lower() or "--value" in result.output


def test_secret_put_reads_from_stdin_when_flag_set() -> None:
    captured: dict = {}

    def fake_upsert(cfg, key, value, **kw):
        captured["value"] = value
        captured["hidden"] = kw.get("hidden")

    with _patch_auth(), _patch_config(), patch.object(sec_commands, "upsert_secret", fake_upsert):
        runner = CliRunner()
        result = runner.invoke(
            sec_commands.secret,
            ["put", "dap_bmc_password", "--value-stdin"],
            input="value-from-stdin\n",
        )
    assert result.exit_code == 0, result.output
    assert captured["value"] == "value-from-stdin"
    assert captured["hidden"] is True
    assert "value-from-stdin" not in result.output


def test_secret_put_reads_from_file(tmp_path) -> None:
    captured: dict = {}

    def fake_upsert(cfg, key, value, **kw):
        captured["value"] = value

    secret_path = tmp_path / "secret.txt"
    secret_path.write_text("value-from-file\n")

    with _patch_auth(), _patch_config(), patch.object(sec_commands, "upsert_secret", fake_upsert):
        runner = CliRunner()
        result = runner.invoke(
            sec_commands.secret,
            ["put", "dap_bmc_password", "--value-file", str(secret_path)],
        )
    assert result.exit_code == 0, result.output
    assert captured["value"] == "value-from-file"
    # The file path shows up, but never the value.
    assert "value-from-file" not in result.output


def test_secret_put_value_file_missing_errors() -> None:
    with _patch_auth(), _patch_config():
        runner = CliRunner()
        result = runner.invoke(
            sec_commands.secret,
            ["put", "k", "--value-file", "/no/such/file"],
        )
    assert result.exit_code != 0
    assert "does not exist" in result.output


def test_secret_put_stdin_plus_file_mutually_exclusive(tmp_path) -> None:
    p = tmp_path / "s.txt"
    p.write_text("x")
    with _patch_auth(), _patch_config():
        runner = CliRunner()
        result = runner.invoke(
            sec_commands.secret,
            ["put", "k", "--value-stdin", "--value-file", str(p)],
            input="y\n",
        )
    assert result.exit_code != 0
    assert "mutually exclusive" in result.output


def test_secret_put_no_channel_no_tty_errors_actionably() -> None:
    """When neither --value-stdin nor --value-file is given AND stdin
    is not a TTY (i.e. running in CI), the call MUST fail with an
    actionable message instead of blocking on the prompt.
    """
    with _patch_auth(), _patch_config():
        runner = CliRunner()
        # CliRunner stdin is non-TTY when `input` is provided as None.
        result = runner.invoke(sec_commands.secret, ["put", "k"])
    assert result.exit_code != 0
    assert "stdin is not a TTY" in result.output or "value channel" in result.output


def test_secret_show_does_not_print_value() -> None:
    """Even if the orchestrator started returning hidden values,
    `dap secret show` MUST not surface them.
    """

    def fake_meta(cfg, key, **kw):
        return {"key": key, "is_hidden_value": True, "visibility": "tenant", "value": None}

    with _patch_auth(), _patch_config(), patch.object(sec_commands, "get_secret_meta", fake_meta):
        runner = CliRunner()
        result = runner.invoke(
            sec_commands.secret,
            [
                "show",
                "dap_bmc_password",
            ],
        )
    assert result.exit_code == 0, result.output
    assert "hidden:     True" in result.output
    assert "<redacted" in result.output


def test_secret_delete_calls_delete_api() -> None:
    captured: dict = {}

    def fake_delete(cfg, key, **kw):
        captured["key"] = key

    with _patch_auth(), _patch_config(), patch.object(sec_commands, "delete_secret_api", fake_delete):
        runner = CliRunner()
        result = runner.invoke(sec_commands.secret, ["delete", "dap_bmc_password"])
    assert result.exit_code == 0, result.output
    assert captured["key"] == "dap_bmc_password"
