"""Tests for ``dap config init`` and ``dap config show`` via CliRunner."""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from dap.config.commands import config


def test_config_init_writes_json(tmp_path: Path) -> None:
    target = tmp_path / "config.json"
    runner = CliRunner()
    result = runner.invoke(
        config,
        [
            "init",
            "--name",
            "ut",
            "--portal",
            "https://dap-portal.example.com",
            "--realm",
            "00000000-0000-0000-0000-000000000001",
            "--path",
            str(target),
        ],
    )
    assert result.exit_code == 0, result.output
    assert target.exists()
    data = json.loads(target.read_text())
    assert data["name"] == "ut"
    assert data["portal_url"] == "https://dap-portal.example.com"
    assert data["orchestrator_url"].endswith("dap-orchestrator.example.com")
    assert data["realm"] == data["org_id"]


def test_config_init_derives_orchestrator_from_portal(tmp_path: Path) -> None:
    target = tmp_path / "config.json"
    runner = CliRunner()
    runner.invoke(
        config,
        [
            "init",
            "--portal",
            "https://dap-portal.example.com",
            "--realm",
            "00000000-0000-0000-0000-000000000001",
            "--path",
            str(target),
        ],
    )
    data = json.loads(target.read_text())
    assert data["orchestrator_url"] == "https://dap-orchestrator.example.com"


def test_config_show_reports_no_admin_when_unprovisioned(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "config.json"
    target.write_text(
        json.dumps(
            {
                "name": "ut",
                "portal_url": "https://dap-portal.example.com",
                "orchestrator_url": "https://dap-orchestrator.example.com",
                "realm": "00000000-0000-0000-0000-000000000001",
                "org_id": "00000000-0000-0000-0000-000000000001",
            }
        )
    )
    # Point load_config at the tmp_path config.json
    monkeypatch.setattr("dap.config.commands.DEFAULT_CONFIG_PATH", target)
    monkeypatch.setattr("dap.config.loader.DEFAULT_CONFIG_PATH", target)
    # load_persisted must look in tmp_path, where no api-client.json exists
    monkeypatch.setenv("HOME", str(tmp_path))
    runner = CliRunner()
    result = runner.invoke(config, ["show"])
    assert result.exit_code == 0, result.output
    assert "ut" in result.output
    assert "not present" in result.output  # session-status line
