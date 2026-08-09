"""Contexts store: round-trip, upsert, and binding resolution."""

import pytest

from dap.errors import DapError
from dap.rest.config import (
    Cluster,
    Config,
    Context,
    User,
    load_config,
    resolve_binding,
    save_config,
)


def _split_config() -> Config:
    cfg = Config()
    cfg.upsert_cluster(Cluster(name="portal", server="https://dap-portal.example.com", insecure_skip_tls_verify=True))
    cfg.upsert_cluster(Cluster(name="orch", server="https://dap-orchestrator.example.com"))
    cfg.upsert_user(User(name="admin", client_id="00000000-0000-0000-0000-000000000010", tenant_id="t1"))
    cfg.upsert_user(User(name="orchadmin"))
    cfg.upsert_context(
        Context(
            name="prod",
            portal_cluster="portal",
            portal_user="admin",
            orchestrator_cluster="orch",
            orchestrator_user="orchadmin",
            outcome="neo",
        )
    )
    cfg.current_context = "prod"
    return cfg


def test_save_load_roundtrip(tmp_path):
    path = tmp_path / "contexts.json"
    cfg = _split_config()
    save_config(cfg, path)
    loaded = load_config(path)
    assert loaded.current_context == "prod"
    assert loaded.cluster("portal").insecure_skip_tls_verify is True
    assert loaded.user("admin").client_id == "00000000-0000-0000-0000-000000000010"
    assert loaded.context("prod").outcome == "neo"


def test_missing_file_yields_empty_config(tmp_path):
    cfg = load_config(tmp_path / "absent.json")
    assert cfg.clusters == [] and cfg.current_context is None


def test_upsert_replaces_by_name():
    cfg = Config()
    cfg.upsert_cluster(Cluster(name="c", server="https://a"))
    cfg.upsert_cluster(Cluster(name="c", server="https://b"))
    assert len(cfg.clusters) == 1 and cfg.cluster("c").server == "https://b"


def test_resolve_binding_split_context_picks_right_server():
    cfg = _split_config()
    portal = resolve_binding(cfg, "portal")
    orch = resolve_binding(cfg, "orchestrator")
    assert portal.cluster.server == "https://dap-portal.example.com"
    assert portal.user.name == "admin"
    assert orch.cluster.server == "https://dap-orchestrator.example.com"
    assert orch.user.name == "orchadmin"
    assert orch.outcome == "neo"


def test_resolve_binding_errors_without_current_context():
    cfg = _split_config()
    cfg.current_context = None
    with pytest.raises(DapError, match="no current context"):
        resolve_binding(cfg, "portal")


def test_resolve_binding_errors_on_missing_binding():
    cfg = _split_config()
    cfg.upsert_context(Context(name="prod", portal_cluster="portal", portal_user="ghost"))
    with pytest.raises(DapError, match="no resolvable portal binding"):
        resolve_binding(cfg, "portal")
