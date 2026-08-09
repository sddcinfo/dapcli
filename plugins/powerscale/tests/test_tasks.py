"""Tests for @operation lifecycle handlers.

Each test wires up a FakeCtx, mocks the ``PapiClient`` (replacing the
module-level constructor on ``tasks``) and asserts:

- runtime_properties are updated with the expected keys
- mutating operations call PAPI with the expected method + path
- delete operations swallow ``AEC_NOT_FOUND``
- secret-bearing operations NEVER place the secret value in
  runtime_properties (regression for P0).
"""

from __future__ import annotations

import pytest

pytest.importorskip("powerscale_plugin", reason="powerscale_plugin not installed")

from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest

from tests.conftest import StubRelationship, make_cluster_target, make_user_target  # type: ignore

# ----- helpers -------------------------------------------------------------


@contextmanager
def _patched_papi(monkeypatch, papi):
    """Replace tasks.PapiClient with a factory that yields ``papi``."""
    from powerscale_plugin import tasks

    class _CM:
        def __enter__(self_inner):
            return papi

        def __exit__(self_inner, *exc):
            return None

    monkeypatch.setattr(tasks, "PapiClient", lambda *a, **kw: _CM())
    yield


def _wire_cluster(fake_ctx):
    fake_ctx.node.properties = {
        "host": "192.0.2.10",
        "user": "admin",
        "password": "lab",
        "verify_tls": False,
    }


def _wire_relationship_to_cluster(fake_ctx):
    fake_ctx.instance.relationships = [StubRelationship(target=make_cluster_target())]


# ----- Cluster.probe -------------------------------------------------------


def test_probe_cluster_populates_runtime(fake_ctx, monkeypatch):
    _wire_cluster(fake_ctx)
    papi = MagicMock()
    papi.get.side_effect = [
        {"name": "psf"},
        {"nodes": [{"release": "9.14.0.0", "build": "B_9_14"}]},
        {"nodes": [{"lnn": 1, "id": 1, "status": "ok"}, {"lnn": 2, "id": 2, "status": "ok"}]},
    ]
    with _patched_papi(monkeypatch, papi):
        from powerscale_plugin import tasks

        tasks.probe_cluster()
    rp = fake_ctx.instance.runtime_properties
    assert rp["cluster_name"] == "psf"
    assert rp["onefs_version"] == "9.14.0.0"
    assert rp["node_count"] == 2
    assert len(rp["nodes"]) == 2


def test_probe_cluster_warns_on_unhealthy_node(fake_ctx, monkeypatch):
    _wire_cluster(fake_ctx)
    papi = MagicMock()
    papi.get.side_effect = [
        {"name": "psf"},
        {"nodes": [{"release": "9.14.0.0"}]},
        {"nodes": [{"lnn": 1, "status": "DEGRADED"}]},
    ]
    with _patched_papi(monkeypatch, papi):
        from powerscale_plugin import tasks

        tasks.probe_cluster()
    warns = [m for level, m in fake_ctx.logger.messages if level == "warning"]
    assert any("unhealthy" in m for m in warns)


# ----- MonitorUser ---------------------------------------------------------


def test_create_monitor_user_creates_when_absent(fake_ctx, monkeypatch):
    fake_ctx.node.properties = {"username": "monitor", "password": "p", "enabled": True}
    _wire_relationship_to_cluster(fake_ctx)
    papi = MagicMock()
    from powerscale_plugin import tasks

    monkeypatch.setattr(tasks, "find_user", lambda *a, **kw: None)
    monkeypatch.setattr(tasks, "role_has_member", lambda *a, **kw: False)
    with _patched_papi(monkeypatch, papi):
        tasks.create_monitor_user()
    assert any("auth/users" in str(c) for c in papi.post.call_args_list)
    assert fake_ctx.instance.runtime_properties["username"] == "monitor"


def test_create_monitor_user_drift_reconciles_enabled(fake_ctx, monkeypatch):
    fake_ctx.node.properties = {"username": "monitor", "password": "p", "enabled": False}
    _wire_relationship_to_cluster(fake_ctx)
    papi = MagicMock()
    from powerscale_plugin import tasks

    monkeypatch.setattr(tasks, "find_user", lambda *a, **kw: {"enabled": True})
    monkeypatch.setattr(tasks, "role_has_member", lambda *a, **kw: True)
    with _patched_papi(monkeypatch, papi):
        tasks.create_monitor_user()
    put_calls = papi.put.call_args_list
    assert any("auth/users/monitor" in str(c) for c in put_calls)
    assert put_calls[0].kwargs["json_body"] == {"enabled": False}


def test_delete_monitor_user_swallows_404(fake_ctx, monkeypatch):
    fake_ctx.node.properties = {"username": "monitor"}
    fake_ctx.instance.runtime_properties["username"] = "monitor"
    _wire_relationship_to_cluster(fake_ctx)
    papi = MagicMock()
    # delete returns None (200/204/expected 404 swallowed by helper)
    papi.delete.return_value = None
    with _patched_papi(monkeypatch, papi):
        from powerscale_plugin import tasks

        tasks.delete_monitor_user()
    assert "username" not in fake_ctx.instance.runtime_properties


# ----- S3Service validator -------------------------------------------------


def test_validate_s3_service_passes_when_enabled(fake_ctx, monkeypatch):
    _wire_relationship_to_cluster(fake_ctx)
    papi = MagicMock()
    papi.get.return_value = {
        "settings": {"service": True, "http_port": 9020, "https_port": 9021, "https_only": True}
    }
    with _patched_papi(monkeypatch, papi):
        from powerscale_plugin import tasks

        tasks.validate_s3_service()
    assert fake_ctx.instance.runtime_properties["s3_service"] is True
    assert fake_ctx.instance.runtime_properties["https_port"] == 9021


def test_validate_s3_service_fails_closed_when_disabled(fake_ctx, monkeypatch):
    _wire_relationship_to_cluster(fake_ctx)
    papi = MagicMock()
    papi.get.return_value = {"settings": {"service": False}}
    with _patched_papi(monkeypatch, papi):
        from cloudify.exceptions import NonRecoverableError

        from powerscale_plugin import tasks

        with pytest.raises(NonRecoverableError, match="DISABLED"):
            tasks.validate_s3_service()


# ----- SmbShare drift ------------------------------------------------------


def test_create_smb_share_creates_when_absent(fake_ctx, monkeypatch):
    fake_ctx.node.properties = {
        "name": "share1",
        "path": "/ifs/dap/share1",
        "zone": "System",
        "read_only": False,
        "permissions": [],
    }
    _wire_relationship_to_cluster(fake_ctx)
    papi = MagicMock()
    from powerscale_plugin import tasks

    monkeypatch.setattr(tasks, "find_smb_share", lambda *a, **kw: None)
    monkeypatch.setattr(tasks, "ensure_namespace_path", lambda *a, **kw: None)
    with _patched_papi(monkeypatch, papi):
        tasks.create_smb_share()
    assert papi.post.called
    assert not papi.put.called
    assert fake_ctx.instance.runtime_properties["smb_share_name"] == "share1"


def test_create_smb_share_no_drift_skips_put(fake_ctx, monkeypatch):
    fake_ctx.node.properties = {
        "name": "share1",
        "path": "/ifs/dap/share1",
        "zone": "System",
        "permissions": [],
        "browsable": True,
    }
    _wire_relationship_to_cluster(fake_ctx)
    papi = MagicMock()
    from powerscale_plugin import tasks

    monkeypatch.setattr(
        tasks,
        "find_smb_share",
        lambda *a, **kw: {
            "name": "share1",
            "path": "/ifs/dap/share1",
            "browsable": True,
            "permissions": [],
        },
    )
    monkeypatch.setattr(tasks, "ensure_namespace_path", lambda *a, **kw: None)
    with _patched_papi(monkeypatch, papi):
        tasks.create_smb_share()
    assert not papi.post.called
    assert not papi.put.called


def test_create_smb_share_drift_puts_delta(fake_ctx, monkeypatch):
    fake_ctx.node.properties = {
        "name": "share1",
        "path": "/ifs/dap/share1",
        "zone": "System",
        "permissions": [],
        "browsable": False,
    }
    _wire_relationship_to_cluster(fake_ctx)
    papi = MagicMock()
    from powerscale_plugin import tasks

    monkeypatch.setattr(
        tasks,
        "find_smb_share",
        lambda *a, **kw: {
            "name": "share1",
            "path": "/ifs/dap/share1",
            "browsable": True,
            "permissions": [],
        },
    )
    monkeypatch.setattr(tasks, "ensure_namespace_path", lambda *a, **kw: None)
    with _patched_papi(monkeypatch, papi):
        tasks.create_smb_share()
    args, kwargs = papi.put.call_args
    assert "/platform/7/protocols/smb/shares/share1" in args[0]
    assert kwargs["json_body"] == {"browsable": False}


# ----- S3 bucket -----------------------------------------------------------


def test_create_s3_bucket_creates_when_absent(fake_ctx, monkeypatch):
    fake_ctx.node.properties = {
        "name": "bucket1",
        "path": "/ifs/dap/bucket1",
        "owner": "tenant1",
        "zone": "System",
        "acl": [],
    }
    _wire_relationship_to_cluster(fake_ctx)
    papi = MagicMock()
    from powerscale_plugin import tasks

    monkeypatch.setattr(tasks, "find_bucket", lambda *a, **kw: None)
    monkeypatch.setattr(tasks, "ensure_namespace_path", lambda *a, **kw: None)
    with _patched_papi(monkeypatch, papi):
        tasks.create_s3_bucket()
    assert papi.post.called
    assert fake_ctx.instance.runtime_properties["s3_bucket_name"] == "bucket1"


# ----- S3AccessKey regression: secret value never in runtime_properties ---


def test_create_s3_access_key_never_stores_secret_value(fake_ctx, monkeypatch, rest_client):
    fake_ctx.node.properties = {
        "s3_endpoint_host": "onefs.example.com",
        "s3_endpoint_port": 9021,
        "s3_endpoint_https": True,
    }
    fake_ctx.instance.id = "key-instance-1"
    fake_ctx.deployment.id = "deploy-1"
    fake_ctx.instance.relationships = [
        StubRelationship(
            target=make_user_target("tenant1"),
            type="cloudify.relationships.depends_on",
        ),
        StubRelationship(
            target=make_cluster_target(host="onefs.example.com"),
        ),
    ]
    papi = MagicMock()
    papi.post.return_value = {
        "keys": {
            "access_id": "1_tenant1_accid",
            "secret_key": "TOP_SECRET_VALUE",
            "secret_key_timestamp": 1779371047,
        }
    }
    with _patched_papi(monkeypatch, papi):
        from powerscale_plugin import tasks

        tasks.create_s3_access_key()
    rp = fake_ctx.instance.runtime_properties
    # Regression: minted value must NEVER land in runtime_properties
    for k, v in rp.items():
        assert v != "TOP_SECRET_VALUE", f"secret leaked at key {k!r}"
    assert "secret_access_key" not in rp
    assert rp["access_id"] == "1_tenant1_accid"
    expected_name = "s3_deploy-1_key-instance-1_secret_access_key"
    assert rp["secret_access_key_secret_name"] == expected_name
    rest_client.secrets.create.assert_called_once()
    call = rest_client.secrets.create.call_args
    assert call.kwargs["key"] == expected_name
    assert call.kwargs["value"] == "TOP_SECRET_VALUE"


def test_delete_s3_access_key_calls_bare_delete_path(fake_ctx, monkeypatch, rest_client):
    fake_ctx.instance.runtime_properties.update(
        {
            "principal_username": "tenant1",
            "access_id": "1_tenant1_accid",
            "secret_access_key_secret_name": "s3_deploy-1_key-1_secret_access_key",
        }
    )
    fake_ctx.instance.relationships = [
        StubRelationship(target=make_cluster_target()),
    ]
    papi = MagicMock()
    papi.delete.return_value = None
    with _patched_papi(monkeypatch, papi):
        from powerscale_plugin import tasks

        tasks.delete_s3_access_key()
    # MUST be the bare /keys/<user> path -- not /keys/<user>/<access_id>
    delete_path = papi.delete.call_args.args[0]
    assert delete_path == "/platform/16/protocols/s3/keys/tenant1"
    rest_client.secrets.delete.assert_called_once_with(key="s3_deploy-1_key-1_secret_access_key")
    for k in ("access_id", "secret_access_key_secret_name", "principal_username"):
        assert k not in fake_ctx.instance.runtime_properties


# ----- Snapshot ------------------------------------------------------------


def test_create_snapshot_creates_when_absent(fake_ctx, monkeypatch):
    fake_ctx.node.properties = {"name": "nightly", "path": "/ifs/dap"}
    _wire_relationship_to_cluster(fake_ctx)
    papi = MagicMock()
    papi.post.return_value = {"id": 42, "name": "nightly"}
    from powerscale_plugin import tasks

    monkeypatch.setattr(tasks, "find_snapshot", lambda *a, **kw: None)
    with _patched_papi(monkeypatch, papi):
        tasks.create_snapshot()
    assert fake_ctx.instance.runtime_properties["snapshot_id"] == 42
    assert papi.post.called


def test_create_snapshot_adopts_existing(fake_ctx, monkeypatch):
    fake_ctx.node.properties = {"name": "nightly", "path": "/ifs/dap"}
    _wire_relationship_to_cluster(fake_ctx)
    papi = MagicMock()
    from powerscale_plugin import tasks

    monkeypatch.setattr(tasks, "find_snapshot", lambda *a, **kw: {"id": 9, "name": "nightly"})
    with _patched_papi(monkeypatch, papi):
        tasks.create_snapshot()
    assert fake_ctx.instance.runtime_properties["snapshot_id"] == 9
    assert not papi.post.called


# ----- Quota drift ---------------------------------------------------------


def test_create_quota_drift_puts_delta(fake_ctx, monkeypatch):
    fake_ctx.node.properties = {
        "path": "/ifs/dap",
        "type": "directory",
        "enforced": True,
        "container": True,
        "thresholds": {"hard": 2 * 1024 * 1024},
    }
    _wire_relationship_to_cluster(fake_ctx)
    papi = MagicMock()
    from powerscale_plugin import tasks

    monkeypatch.setattr(
        tasks,
        "find_quota",
        lambda *a, **kw: {
            "id": "qid",
            "path": "/ifs/dap",
            "type": "directory",
            "enforced": True,
            "container": True,
            "thresholds": {"hard": 1 * 1024 * 1024},
        },
    )
    with _patched_papi(monkeypatch, papi):
        tasks.create_quota()
    args, kwargs = papi.put.call_args
    assert "/quotas/qid" in args[0]
    assert kwargs["json_body"] == {"thresholds": {"hard": 2 * 1024 * 1024}}
