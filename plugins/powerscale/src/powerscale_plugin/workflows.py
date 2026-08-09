"""Top-level workflows for the PowerScale plugin.

Workflows operate at the deployment level
(``dap blueprint execute <deployment> <workflow>``). They walk the
deployment's node graph, find the relevant instances, and drive
multi-node actions that don't fit the per-node lifecycle interface.
"""

from __future__ import annotations

import json
from typing import Any

from cloudify.decorators import workflow
from cloudify.exceptions import NonRecoverableError

from .papi import ClusterConnection, PapiClient, PapiError
from .secrets import SecretStore


def _connection_from_node_props(props: dict) -> ClusterConnection:
    if not props.get("host") or not props.get("password"):
        raise NonRecoverableError("cluster node properties missing host/password")
    return ClusterConnection(
        host=props["host"],
        user=props.get("user") or "admin",
        password=props["password"],
        verify_tls=bool(props.get("verify_tls", True)),
        ca_bundle=props.get("ca_bundle") or None,
        port=int(props.get("port") or 8080),
    )


def _papi_for_instance(ctx, instance) -> PapiClient:
    """Find a Cluster relationship on this instance, build a PapiClient."""
    for rel in instance.relationships:
        target = rel.target_node
        props = dict(target.properties)
        if props.get("host") and props.get("password"):
            return PapiClient(_connection_from_node_props(props), logger=ctx.logger)
    raise NonRecoverableError(f"instance {instance.id} has no Cluster relationship")


def _papi_for_cluster_node(ctx, instance) -> PapiClient:
    """Build a PapiClient from a Cluster instance's OWN node properties.

    A Cluster node holds its own host/password; it does not reach a
    Cluster through a relationship (it is the relationship target for
    other nodes). Building from ``instance.relationships`` here would
    either pick an unrelated target or find none at all.
    """
    props = dict(instance.node.properties)
    if not props.get("host") or not props.get("password"):
        raise NonRecoverableError(f"Cluster instance {instance.id} missing host/password")
    return PapiClient(_connection_from_node_props(props), logger=ctx.logger)


# ======================================================================
# rotate_s3_keys


@workflow
def rotate_s3_keys(ctx, s3_access_key_node_instance_id: str | None = None, **kwargs):
    """Rotate S3 access keys for one or all S3AccessKey instances.

    OneFS rotates server-side via a single POST to
    ``/platform/16/protocols/s3/keys/{user}``  -- the prior secret remains
    valid for the cluster-configured grace window (~600s), and the
    ``access_id`` does not change. The plugin updates the existing DAP
    Secret value in place so consumers' ``{get_secret: ...}`` refs
    survive.
    """
    targets = []
    for ni in ctx.node_instances:
        if ni.node.type_hierarchy and "powerscale.nodes.S3AccessKey" in ni.node.type_hierarchy:
            if s3_access_key_node_instance_id and ni.id != s3_access_key_node_instance_id:
                continue
            targets.append(ni)
    if not targets:
        raise NonRecoverableError("rotate_s3_keys: no S3AccessKey node instances found")
    for ni in targets:
        rp = dict(ni.runtime_properties or {})
        username = rp.get("principal_username")
        secret_name = rp.get("secret_access_key_secret_name")
        if not username or not secret_name:
            ctx.logger.warning(
                "rotate_s3_keys: %s missing principal/secret_name; skipping",
                ni.id,
            )
            continue
        with _papi_for_instance(ctx, ni) as papi:
            body = papi.post(f"/platform/16/protocols/s3/keys/{username}")
        keys = body.get("keys") if isinstance(body, dict) else {}
        new_secret = keys.get("secret_key") if isinstance(keys, dict) else None
        if not new_secret:
            raise NonRecoverableError(
                f"rotate_s3_keys: PAPI response missing secret_key for {username}"
            )
        SecretStore(logger=ctx.logger).update(secret_name, new_secret)
        # Update the rotation timestamp on the instance; access_id is unchanged.
        new_rp: dict[str, Any] = {
            "secret_key_timestamp": keys.get("secret_key_timestamp"),
            "last_rotation_old_key_expiry": keys.get("old_key_expiry"),
        }
        try:
            ni.update_runtime_properties(new_rp)
        except AttributeError:
            # Older API surface: rp dict assignment.
            for k, v in new_rp.items():
                ni.runtime_properties[k] = v
        ctx.logger.info(
            "Rotated S3 key for user=%s access_id=%s secret_name=%s (old key valid until %s)",
            username,
            rp.get("access_id"),
            secret_name,
            keys.get("old_key_expiry"),
        )


# ======================================================================
# audit_cluster


@workflow
def audit_cluster(ctx, **kwargs):
    """Emit a per-cluster audit snapshot.

    Pulls cluster events, license summary, node health into a JSON
    blob and stores it as a deployment-scoped runtime property
    ``last_audit`` on every Cluster node instance.
    """
    cluster_instances = [
        ni
        for ni in ctx.node_instances
        if ni.node.type_hierarchy and "powerscale.nodes.Cluster" in ni.node.type_hierarchy
    ]
    if not cluster_instances:
        raise NonRecoverableError("audit_cluster: no Cluster node instances")
    for ni in cluster_instances:
        with _papi_for_cluster_node(ctx, ni) as papi:
            audit: dict[str, Any] = {
                "cluster": ni.runtime_properties.get("cluster_name"),
                "onefs_version": ni.runtime_properties.get("onefs_version"),
            }
            try:
                events = papi.get("/platform/3/event/eventgroup-occurrences")
                audit["event_count"] = len(events.get("eventgroups") or [])
            except PapiError as e:
                ctx.logger.warning("event collection failed for %s: %s", ni.id, e)
                audit["event_count"] = None
            try:
                licenses = papi.get("/platform/15/license/licenses")
                audit["license"] = {
                    "base_only": licenses.get("base_only_licenses") or [],
                    "evaluatable": licenses.get("evaluatable") or [],
                }
            except PapiError as e:
                ctx.logger.warning("license fetch failed for %s: %s", ni.id, e)
            try:
                nodes = papi.get("/platform/3/cluster/nodes")
                node_list = nodes.get("nodes") or []
                audit["nodes"] = [
                    {"lnn": n.get("lnn"), "status": n.get("status")}
                    for n in node_list
                    if isinstance(n, dict)
                ]
            except PapiError as e:
                ctx.logger.warning("node health fetch failed for %s: %s", ni.id, e)
        new_rp = {"last_audit": json.dumps(audit, default=str)}
        try:
            ni.update_runtime_properties(new_rp)
        except AttributeError:
            for k, v in new_rp.items():
                ni.runtime_properties[k] = v
        ctx.logger.info(
            "Audit recorded for %s: events=%s license_base=%d",
            audit.get("cluster"),
            audit.get("event_count"),
            len((audit.get("license") or {}).get("base_only") or []),
        )
