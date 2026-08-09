"""Tests for top-level workflows.

The workflow surface receives a Cloudify-style ``ctx`` with
``node_instances``; each instance exposes ``node.type_hierarchy``,
``runtime_properties``, and ``relationships``. Stand-ins are assembled
to drive the workflow without a real orchestrator.
"""

from __future__ import annotations

import pytest

pytest.importorskip("powerscale_plugin", reason="powerscale_plugin not installed")

from dataclasses import dataclass, field
from typing import Any
from unittest.mock import MagicMock


@dataclass
class _WfNode:
    type_hierarchy: list[str]
    properties: dict[str, Any] = field(default_factory=dict)


@dataclass
class _WfTargetNode:
    properties: dict[str, Any]


@dataclass
class _WfRelationship:
    target_node: _WfTargetNode


@dataclass
class _WfInstance:
    id: str
    node: _WfNode
    runtime_properties: dict[str, Any] = field(default_factory=dict)
    relationships: list = field(default_factory=list)

    def update_runtime_properties(self, new_rp: dict) -> None:
        self.runtime_properties.update(new_rp)


@dataclass
class _WfCtx:
    node_instances: list
    logger: Any = field(default_factory=MagicMock)


CLUSTER_PROPS = {
    "host": "192.0.2.10",
    "user": "admin",
    "password": "lab",
    "verify_tls": False,
}


def _make_access_key_instance(*, instance_id="key-1", username="tenant1"):
    inst = _WfInstance(
        id=instance_id,
        node=_WfNode(type_hierarchy=["cloudify.nodes.Root", "powerscale.nodes.S3AccessKey"]),
        runtime_properties={
            "principal_username": username,
            "access_id": "1_" + username + "_accid",
            "secret_access_key_secret_name": f"s3_deploy_{instance_id}_secret_access_key",
        },
        relationships=[_WfRelationship(target_node=_WfTargetNode(properties=dict(CLUSTER_PROPS)))],
    )
    return inst


def _make_cluster_instance():
    return _WfInstance(
        id="cluster-1",
        node=_WfNode(
            type_hierarchy=["cloudify.nodes.Root", "powerscale.nodes.Cluster"],
            properties=dict(CLUSTER_PROPS),
        ),
        runtime_properties={"cluster_name": "psf", "onefs_version": "9.14.0.0"},
        relationships=[_WfRelationship(target_node=_WfTargetNode(properties=dict(CLUSTER_PROPS)))],
    )


def test_rotate_s3_keys_updates_dap_secret_in_place(monkeypatch, rest_client):
    """POST /keys/{user} → secret_store.update(secret_name, new_value).

    access_id is unchanged across rotation by OneFS contract; secret_name
    must remain stable so consumers' get_secret refs survive.
    """
    from powerscale_plugin import workflows

    # Fake the PapiClient: return a rotation response.
    class _PapiCM:
        def __enter__(self_inner):
            papi = MagicMock()
            papi.post.return_value = {
                "keys": {
                    "access_id": "1_tenant1_accid",
                    "secret_key": "NEW_SECRET",
                    "old_key_expiry": 1779371647,
                    "secret_key_timestamp": 1779371047,
                }
            }
            self_inner.papi = papi
            return papi

        def __exit__(self_inner, *exc):
            return None

    monkeypatch.setattr(workflows, "PapiClient", lambda *a, **kw: _PapiCM())
    inst = _make_access_key_instance(instance_id="key-1", username="tenant1")
    ctx = _WfCtx(node_instances=[inst])

    workflows.rotate_s3_keys(ctx)

    rest_client.secrets.update.assert_called_once_with(
        key="s3_deploy_key-1_secret_access_key", value="NEW_SECRET"
    )
    # access_id is unchanged
    assert inst.runtime_properties["access_id"] == "1_tenant1_accid"
    assert inst.runtime_properties["secret_key_timestamp"] == 1779371047


def test_rotate_s3_keys_skips_instances_with_missing_metadata(monkeypatch, rest_client):
    from powerscale_plugin import workflows

    monkeypatch.setattr(workflows, "PapiClient", lambda *a, **kw: None)
    inst = _make_access_key_instance()
    inst.runtime_properties.pop("principal_username")
    ctx = _WfCtx(node_instances=[inst])

    workflows.rotate_s3_keys(ctx)
    rest_client.secrets.update.assert_not_called()


def test_audit_cluster_stores_summary(monkeypatch):
    from powerscale_plugin import workflows

    class _PapiCM:
        def __enter__(self_inner):
            papi = MagicMock()
            papi.get.side_effect = [
                {"eventgroups": [{"id": 1}, {"id": 2}]},
                {"base_only_licenses": ["HARDENING"], "evaluatable": ["SMARTQUOTAS"]},
                {"nodes": [{"lnn": 1, "status": "ok"}]},
            ]
            return papi

        def __exit__(self_inner, *exc):
            return None

    monkeypatch.setattr(workflows, "PapiClient", lambda *a, **kw: _PapiCM())
    inst = _make_cluster_instance()
    ctx = _WfCtx(node_instances=[inst])

    workflows.audit_cluster(ctx)

    import json

    audit = json.loads(inst.runtime_properties["last_audit"])
    assert audit["cluster"] == "psf"
    assert audit["event_count"] == 2
    assert audit["license"]["base_only"] == ["HARDENING"]
