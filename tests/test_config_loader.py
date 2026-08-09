"""Tests for dap.config.loader -- ClusterConfig + credential resolver."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dap.config.loader import ClusterConfig, get_credential, load_config
from dap.errors import DapError


def _good_config_dict() -> dict:
    return {
        "name": "ut",
        "portal_url": "https://dap-portal.example.com",
        "orchestrator_url": "https://dap-orchestrator.example.com",
        "realm": "00000000-0000-0000-0000-000000000001",
        "org_id": "00000000-0000-0000-0000-000000000001",
        "ca_bundle": None,
    }


def test_load_config_happy_path(tmp_path: Path) -> None:
    p = tmp_path / "config.json"
    p.write_text(json.dumps(_good_config_dict()))
    cfg = load_config(p)
    assert isinstance(cfg, ClusterConfig)
    assert cfg.name == "ut"
    assert cfg.portal_url.endswith("example.com")
    assert cfg.onprem_token_url.endswith("/api/v1/oidc/token")


def test_load_config_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(DapError, match="No config at"):
        load_config(tmp_path / "does-not-exist.json")


def test_load_config_malformed_json_raises(tmp_path: Path) -> None:
    p = tmp_path / "config.json"
    p.write_text("not json {{{")
    with pytest.raises(DapError, match="not valid JSON"):
        load_config(p)


def test_load_config_missing_key_raises(tmp_path: Path) -> None:
    p = tmp_path / "config.json"
    bad = _good_config_dict()
    del bad["realm"]
    p.write_text(json.dumps(bad))
    with pytest.raises(DapError, match="missing required key"):
        load_config(p)


def test_get_credential_from_env(monkeypatch) -> None:
    monkeypatch.setenv("DAP_TEST_KEY", "shh")
    assert get_credential("DAP_TEST_KEY") == "shh"


def test_get_credential_missing_raises(monkeypatch) -> None:
    monkeypatch.delenv("DAP_TEST_KEY", raising=False)
    monkeypatch.delenv("DAP_CREDS_AGE_FILE", raising=False)
    monkeypatch.delenv("DAP_AGE_IDENTITY", raising=False)
    with pytest.raises(DapError, match="not found in environment"):
        get_credential("DAP_TEST_KEY", hint="set DAP_TEST_KEY to something")
