"""Lifecycle operation handlers wired into the DAP mgmtworker.

Every mutating operation is reconcile-first: read current state, then
either create (absent) or PUT a minimal delta (drifted), never PUT a
full body blindly. Delete operations swallow ``AEC_NOT_FOUND`` so
retries converge.

Credentials never appear in argv, env, or unredacted logs.
``runtime_properties`` records identifiers and public metadata only  --
minted S3 secret values are persisted to the DAP Secret store via
``secrets.SecretStore``.
"""

from __future__ import annotations

from typing import Any

from cloudify import ctx
from cloudify.decorators import operation
from cloudify.exceptions import NonRecoverableError

from .papi import ClusterConnection, PapiClient, PapiError
from .reconcile import (
    diff_bucket,
    diff_nfs_export,
    diff_quota,
    diff_smb_share,
    ensure_namespace_path,
    find_bucket,
    find_nfs_export,
    find_quota,
    find_smb_share,
    find_snapshot,
    find_user,
    role_has_member,
)
from .secrets import SecretStore

# ======================================================================
# helpers


def _connection_from_props(props: dict) -> ClusterConnection:
    if not props.get("host"):
        raise NonRecoverableError("cluster connection requires 'host'")
    if not props.get("password"):
        raise NonRecoverableError(
            "cluster connection requires 'password' (use {get_secret: ...} in the blueprint)"
        )
    return ClusterConnection(
        host=props["host"],
        user=props.get("user") or "admin",
        password=props["password"],
        verify_tls=bool(props.get("verify_tls", True)),
        ca_bundle=props.get("ca_bundle") or None,
        port=int(props.get("port") or 8080),
    )


def _papi_for_self() -> PapiClient:
    """Build a PAPI client from the current node's own properties."""
    conn = _connection_from_props(dict(ctx.node.properties))
    return PapiClient(conn, logger=ctx.logger)


def _papi_for_cluster_target() -> PapiClient:
    """Walk relationships, find a Cluster target, build a PAPI client."""
    for rel in ctx.instance.relationships:
        props = dict(rel.target.node.properties)
        if "host" in props and "password" in props:
            return PapiClient(_connection_from_props(props), logger=ctx.logger)
    raise NonRecoverableError("no connected_to relationship to a powerscale.nodes.Cluster found")


def _resolve_zone_name(default: str = "System") -> str:
    """Walk relationships, return the first AccessZone target's name."""
    for rel in ctx.instance.relationships:
        target_props = rel.target.node.properties
        target_runtime = rel.target.instance.runtime_properties
        if "zone_name" in target_runtime:
            return target_runtime["zone_name"]
        if target_props.get("name") and target_props.get("_is_zone"):
            return target_props["name"]
    return default


def _resolve_username_for_key() -> str:
    """Walk relationships, return the linked S3User's username."""
    for rel in ctx.instance.relationships:
        runtime = rel.target.instance.runtime_properties
        if "username" in runtime:
            return runtime["username"]
        props = rel.target.node.properties
        if props.get("username"):
            return props["username"]
    raise NonRecoverableError(
        "S3AccessKey requires a relationship to a powerscale.nodes.S3User "
        "(or another node exposing 'username')"
    )


def _swallow_not_found(exc: PapiError) -> bool:
    return exc.code == "AEC_NOT_FOUND" or exc.status == 404


# ======================================================================
# Cluster


@operation
def probe_cluster(**kwargs):
    """Verify connectivity and capture cluster identity/version/nodes."""
    with _papi_for_self() as papi:
        try:
            identity = papi.get("/platform/3/cluster/identity")
            version = papi.get("/platform/3/cluster/version")
            nodes = papi.get("/platform/3/cluster/nodes")
        except PapiError as e:
            raise NonRecoverableError(
                f"PowerScale probe failed for {ctx.node.properties['host']}: {e}"
            ) from e

    cluster_name = identity.get("name") if isinstance(identity, dict) else ""
    onefs_version = ""
    if isinstance(version, dict):
        node_versions = version.get("nodes") or []
        if node_versions and isinstance(node_versions[0], dict):
            onefs_version = node_versions[0].get("release") or ""

    node_list = nodes.get("nodes") or [] if isinstance(nodes, dict) else []
    node_summary = []
    healthy = True
    for n in node_list:
        if not isinstance(n, dict):
            continue
        health = n.get("status") or n.get("state", {}).get("smb", "") or "?"
        node_summary.append(
            {
                "lnn": n.get("lnn"),
                "id": n.get("id"),
                "release": (n.get("release") or onefs_version),
                "status": health,
            }
        )
        if isinstance(health, str) and health.lower() not in ("ok", "online", "?"):
            healthy = False
    ctx.instance.runtime_properties["cluster_name"] = cluster_name
    ctx.instance.runtime_properties["onefs_version"] = onefs_version
    ctx.instance.runtime_properties["node_count"] = len(node_summary)
    ctx.instance.runtime_properties["nodes"] = node_summary
    ctx.instance.update()
    if not healthy:
        ctx.logger.warning(
            "PowerScale cluster %s has at least one unhealthy node",
            cluster_name,
        )
    ctx.logger.info(
        "PowerScale probe OK: %s release=%s nodes=%d",
        cluster_name,
        onefs_version,
        len(node_summary),
    )


@operation
def record_cluster_facts(**kwargs):
    """Capture external-ips, statfs, license summary, smartconnect zone."""
    with _papi_for_self() as papi:
        try:
            external_ips = papi.get("/platform/15/cluster/external-ips")
            statfs = papi.get("/platform/3/cluster/statfs")
        except PapiError as e:
            raise NonRecoverableError(f"record_cluster_facts failed: {e}") from e
        try:
            licenses = papi.get("/platform/15/license/licenses")
        except PapiError:
            licenses = {}
        smartconnect = None
        try:
            pools = papi.get("/platform/15/network/groupnets/groupnet0/subnets/subnet0/pools")
            pool_list = pools.get("pools") or [] if isinstance(pools, dict) else []
            if pool_list:
                smartconnect = pool_list[0].get("sc_dns_zone") or pool_list[0].get(
                    "smartconnect_zone"
                )
        except PapiError:
            smartconnect = None

    rp = ctx.instance.runtime_properties
    rp["external_ips"] = list(external_ips) if isinstance(external_ips, list) else []
    rp["total_blocks"] = statfs.get("f_blocks") if isinstance(statfs, dict) else 0
    rp["free_blocks"] = statfs.get("f_bfree") if isinstance(statfs, dict) else 0
    if smartconnect:
        rp["smartconnect_zone"] = smartconnect
    if isinstance(licenses, dict):
        rp["license_summary"] = {
            "base_only": licenses.get("base_only_licenses") or [],
            "evaluatable": licenses.get("evaluatable") or [],
        }
    ctx.instance.update()


@operation
def noop_op(**kwargs):
    """Explicit no-op. Cluster delete has nothing to tear down."""
    return


# ======================================================================
# MonitorUser


@operation
def create_monitor_user(**kwargs):
    """Create a read-only user bound to AuditAdmin. Idempotent + drift-aware."""
    p = ctx.node.properties
    name = p["username"]
    password = p["password"]  # resolved from a DAP secret by the blueprint
    enabled = bool(p.get("enabled", True))
    with _papi_for_cluster_target() as papi:
        current = find_user(papi, name)
        if current is None:
            papi.post(
                "/platform/15/auth/users",
                json_body={
                    "name": name,
                    "password": password,
                    "password_expires": False,
                    "enabled": enabled,
                },
            )
        elif bool(current.get("enabled")) != enabled:
            papi.put(
                f"/platform/15/auth/users/{name}",
                json_body={"enabled": enabled},
            )
        if not role_has_member(papi, "AuditAdmin", name):
            papi.post(
                "/platform/15/auth/roles/AuditAdmin/members",
                json_body={"name": name, "type": "user"},
            )
    ctx.instance.runtime_properties["username"] = name
    ctx.instance.update()
    ctx.logger.info("MonitorUser %r reconciled (enabled=%s)", name, enabled)


@operation
def delete_monitor_user(**kwargs):
    """Delete the monitor user; swallow 404."""
    name = ctx.instance.runtime_properties.get("username") or ctx.node.properties.get("username")
    if not name:
        return
    with _papi_for_cluster_target() as papi:
        try:
            papi.delete(f"/platform/15/auth/users/{name}", expect_status=(404,))
        except PapiError as e:
            if not _swallow_not_found(e):
                raise NonRecoverableError(f"delete_monitor_user failed: {e}") from e
    ctx.instance.runtime_properties.pop("username", None)


# ======================================================================
# AccessZone + SmartConnectPool (read-only adopters)


@operation
def adopt_access_zone(**kwargs):
    name = ctx.node.properties["name"]
    with _papi_for_cluster_target() as papi:
        body = papi.get("/platform/15/zones")
    zones = body.get("zones") or [] if isinstance(body, dict) else []
    matched = next((z for z in zones if z.get("name") == name), None)
    if matched is None:
        raise NonRecoverableError(
            f"AccessZone {name!r} not present on cluster (v1 is read-only adopter)"
        )
    ctx.instance.runtime_properties["zone_name"] = name
    ctx.instance.runtime_properties["zone_id"] = matched.get("id")
    ctx.instance.runtime_properties["zone_path"] = matched.get("path")
    ctx.instance.update()


@operation
def adopt_smartconnect_pool(**kwargs):
    groupnet = ctx.node.properties.get("groupnet") or "groupnet0"
    subnet = ctx.node.properties.get("subnet") or "subnet0"
    pool_name = ctx.node.properties["name"]
    with _papi_for_cluster_target() as papi:
        body = papi.get(f"/platform/15/network/groupnets/{groupnet}/subnets/{subnet}/pools")
    pools = body.get("pools") or [] if isinstance(body, dict) else []
    matched = next((p for p in pools if p.get("name") == pool_name), None)
    if matched is None:
        raise NonRecoverableError(
            f"SmartConnect pool {pool_name!r} not found under "
            f"{groupnet}/{subnet} (v1 is read-only adopter)"
        )
    ctx.instance.runtime_properties.update(
        {
            "pool_name": matched.get("name"),
            "pool_id": matched.get("id"),
            "smartconnect_zone": matched.get("sc_dns_zone"),
            "access_zone": matched.get("access_zone"),
            "ranges": matched.get("ranges") or [],
        }
    )
    ctx.instance.update()


# ======================================================================
# S3Service (precondition validator)


@operation
def validate_s3_service(**kwargs):
    """Fail closed if cluster-global S3 service is disabled.

    Plugin never owns this toggle; enabling S3 is an out-of-band operator
    step.
    """
    with _papi_for_cluster_target() as papi:
        body = papi.get("/platform/16/protocols/s3/settings/global")
    settings = body.get("settings") if isinstance(body, dict) else None
    enabled = bool(settings and settings.get("service"))
    if not enabled:
        raise NonRecoverableError(
            "S3 service is DISABLED on the cluster. Enable out-of-band via "
            "'isi services -a s3 enable' or PUT "
            "/platform/16/protocols/s3/settings/global "
            "{settings:{service:true}}, then redeploy."
        )
    ctx.instance.runtime_properties.update(
        {
            "s3_service": True,
            "http_port": settings.get("http_port", 9020),
            "https_port": settings.get("https_port", 9021),
            "https_only": bool(settings.get("https_only", True)),
        }
    )
    ctx.instance.update()


# ======================================================================
# S3User


@operation
def create_s3_user(**kwargs):
    """Create local user + bind to ``role`` (default SecurityAdmin).

    The password is generated server-side (caller passes one via the
    DAP secret store). The password value is **never** stored in
    ``runtime_properties``; only the DAP secret KEY name is.
    """
    p = ctx.node.properties
    name = p["username"]
    password = p["password"]
    role = p.get("role") or "SecurityAdmin"
    password_secret_name = p.get("password_secret_name") or ""
    enabled = bool(p.get("enabled", True))
    with _papi_for_cluster_target() as papi:
        current = find_user(papi, name)
        if current is None:
            papi.post(
                "/platform/15/auth/users",
                json_body={
                    "name": name,
                    "password": password,
                    "password_expires": False,
                    "enabled": enabled,
                },
            )
        elif bool(current.get("enabled")) != enabled:
            papi.put(
                f"/platform/15/auth/users/{name}",
                json_body={"enabled": enabled},
            )
        if not role_has_member(papi, role, name):
            papi.post(
                f"/platform/15/auth/roles/{role}/members",
                json_body={"name": name, "type": "user"},
            )
    rp = ctx.instance.runtime_properties
    rp["username"] = name
    rp["role"] = role
    if password_secret_name:
        rp["password_secret_name"] = password_secret_name
    ctx.instance.update()


@operation
def delete_s3_user(**kwargs):
    name = ctx.instance.runtime_properties.get("username") or ctx.node.properties.get("username")
    if not name:
        return
    with _papi_for_cluster_target() as papi:
        # Best-effort: revoke any outstanding S3 keys first so the user
        # disappears cleanly.
        try:
            papi.delete(
                f"/platform/16/protocols/s3/keys/{name}",
                expect_status=(404,),
            )
        except PapiError as e:
            if not _swallow_not_found(e):
                ctx.logger.warning("revoke S3 keys for %s failed: %s", name, e)
        try:
            papi.delete(f"/platform/15/auth/users/{name}", expect_status=(404,))
        except PapiError as e:
            if not _swallow_not_found(e):
                raise NonRecoverableError(f"delete_s3_user failed: {e}") from e
    for k in ("username", "role", "password_secret_name"):
        ctx.instance.runtime_properties.pop(k, None)


# ======================================================================
# SmbShare


def _build_smb_body(p: dict, zone: str) -> dict:
    body: dict[str, Any] = {
        "name": p["name"],
        "path": p["path"],
        "zone": zone,
    }
    for k in (
        "description",
        "browsable",
        "read_only",
        "create_permissions",
        "directory_create_mask",
        "file_create_mask",
        "csc_policy",
        "access_based_enumeration",
        "ntfs_acl_support",
        "permissions",
    ):
        if p.get(k) is not None:
            body[k] = p[k]
    return body


@operation
def create_smb_share(**kwargs):
    p = ctx.node.properties
    name = p["name"]
    zone = _resolve_zone_name(p.get("zone") or "System")
    with _papi_for_cluster_target() as papi:
        ensure_namespace_path(papi, p["path"])
        current = find_smb_share(papi, name, zone)
        body = _build_smb_body(dict(p), zone)
        if current is None:
            papi.post(
                "/platform/7/protocols/smb/shares",
                json_body=body,
                params={"zone": zone},
            )
        else:
            delta = diff_smb_share(current, body)
            if delta:
                papi.put(
                    f"/platform/7/protocols/smb/shares/{name}",
                    json_body=delta,
                    params={"zone": zone},
                )
    ctx.instance.runtime_properties["smb_share_name"] = name
    ctx.instance.runtime_properties["smb_zone"] = zone
    ctx.instance.update()


@operation
def configure_smb_share(**kwargs):
    create_smb_share()  # same drift-aware path


@operation
def delete_smb_share(**kwargs):
    name = ctx.instance.runtime_properties.get("smb_share_name") or ctx.node.properties.get("name")
    zone = ctx.instance.runtime_properties.get("smb_zone") or _resolve_zone_name(
        ctx.node.properties.get("zone") or "System"
    )
    with _papi_for_cluster_target() as papi:
        try:
            papi.delete(
                f"/platform/7/protocols/smb/shares/{name}",
                params={"zone": zone},
                expect_status=(404,),
            )
        except PapiError as e:
            if not _swallow_not_found(e):
                raise NonRecoverableError(f"delete_smb_share failed: {e}") from e
    for k in ("smb_share_name", "smb_zone"):
        ctx.instance.runtime_properties.pop(k, None)


# ======================================================================
# NfsExport


def _build_nfs_body(p: dict, zone: str) -> dict:
    body: dict[str, Any] = {"paths": list(p["paths"])}
    for k in (
        "description",
        "read_only",
        "all_dirs",
        "clients",
        "root_clients",
        "read_only_clients",
        "read_write_clients",
        "security_flavors",
    ):
        if p.get(k) is not None:
            body[k] = p[k]
    body["zone"] = zone
    return body


@operation
def create_nfs_export(**kwargs):
    p = ctx.node.properties
    paths = list(p["paths"])
    zone = _resolve_zone_name(p.get("zone") or "System")
    with _papi_for_cluster_target() as papi:
        for path in paths:
            ensure_namespace_path(papi, path)
        current = find_nfs_export(papi, paths, zone)
        body = _build_nfs_body(dict(p), zone)
        if current is None:
            created = papi.post(
                "/platform/4/protocols/nfs/exports",
                json_body=body,
                params={"zone": zone},
            )
            export_id = created.get("id") if isinstance(created, dict) else None
        else:
            export_id = current.get("id")
            delta = diff_nfs_export(current, body)
            if delta:
                papi.put(
                    f"/platform/4/protocols/nfs/exports/{export_id}",
                    json_body=delta,
                    params={"zone": zone},
                )
    ctx.instance.runtime_properties["nfs_export_id"] = export_id
    ctx.instance.runtime_properties["nfs_zone"] = zone
    ctx.instance.runtime_properties["nfs_paths"] = paths
    ctx.instance.update()


@operation
def configure_nfs_export(**kwargs):
    create_nfs_export()


@operation
def delete_nfs_export(**kwargs):
    export_id = ctx.instance.runtime_properties.get("nfs_export_id")
    zone = ctx.instance.runtime_properties.get("nfs_zone") or "System"
    if not export_id:
        return
    with _papi_for_cluster_target() as papi:
        try:
            papi.delete(
                f"/platform/4/protocols/nfs/exports/{export_id}",
                params={"zone": zone},
                expect_status=(404,),
            )
        except PapiError as e:
            if not _swallow_not_found(e):
                raise NonRecoverableError(f"delete_nfs_export failed: {e}") from e
    for k in ("nfs_export_id", "nfs_zone", "nfs_paths"):
        ctx.instance.runtime_properties.pop(k, None)


# ======================================================================
# S3Bucket


def _build_bucket_body(p: dict, zone: str) -> dict:
    body: dict[str, Any] = {
        "name": p["name"],
        "path": p["path"],
        "owner": p["owner"],
    }
    for k in ("description", "object_acl_policy", "acl"):
        if p.get(k) is not None:
            body[k] = p[k]
    body["zone"] = zone
    return body


@operation
def create_s3_bucket(**kwargs):
    p = ctx.node.properties
    name = p["name"]
    zone = _resolve_zone_name(p.get("zone") or "System")
    with _papi_for_cluster_target() as papi:
        ensure_namespace_path(papi, p["path"])
        current = find_bucket(papi, name, zone)
        body = _build_bucket_body(dict(p), zone)
        if current is None:
            papi.post(
                "/platform/16/protocols/s3/buckets",
                json_body=body,
                params={"zone": zone},
            )
        else:
            delta = diff_bucket(current, body)
            if delta:
                papi.put(
                    f"/platform/16/protocols/s3/buckets/{name}",
                    json_body=delta,
                    params={"zone": zone},
                )
    ctx.instance.runtime_properties["s3_bucket_name"] = name
    ctx.instance.runtime_properties["s3_bucket_path"] = p["path"]
    ctx.instance.runtime_properties["s3_zone"] = zone
    ctx.instance.update()


@operation
def configure_s3_bucket(**kwargs):
    create_s3_bucket()


@operation
def delete_s3_bucket(**kwargs):
    name = ctx.instance.runtime_properties.get("s3_bucket_name") or ctx.node.properties.get("name")
    zone = ctx.instance.runtime_properties.get("s3_zone") or "System"
    with _papi_for_cluster_target() as papi:
        try:
            papi.delete(
                f"/platform/16/protocols/s3/buckets/{name}",
                params={"zone": zone},
                expect_status=(404,),
            )
        except PapiError as e:
            if not _swallow_not_found(e):
                raise NonRecoverableError(f"delete_s3_bucket failed: {e}") from e
    for k in ("s3_bucket_name", "s3_bucket_path", "s3_zone"):
        ctx.instance.runtime_properties.pop(k, None)


# ======================================================================
# S3AccessKey section: secret-bearing keys


def _s3_secret_name() -> str:
    """Stable per-deployment + per-node-instance DAP secret key."""
    return f"s3_{ctx.deployment.id}_{ctx.instance.id}_secret_access_key"


def _s3_endpoint_from_props(p: dict) -> str:
    host = p.get("s3_endpoint_host") or ""
    if not host:
        # Fall back to the Cluster relationship's host.
        for rel in ctx.instance.relationships:
            tp = rel.target.node.properties
            if tp.get("host"):
                host = tp["host"]
                break
    port = int(p.get("s3_endpoint_port") or 9021)
    scheme = "https" if p.get("s3_endpoint_https", True) else "http"
    return f"{scheme}://{host}:{port}"


@operation
def create_s3_access_key(**kwargs):
    """Mint an S3 access key for the linked S3User.

    Stores the secret in the DAP Secret store under a stable name and
    persists only the public ``access_id`` (and the secret KEY name) in
    ``runtime_properties``. ``secret_key`` value never appears in
    ``runtime_properties``.
    """
    p = dict(ctx.node.properties)
    username = _resolve_username_for_key()
    secret_name = _s3_secret_name()
    secret_store = SecretStore(logger=ctx.logger)
    rp = ctx.instance.runtime_properties
    existing_access_id = rp.get("access_id")
    if existing_access_id:
        # Idempotent (reconcile-first): a key was already minted for this
        # instance and its secret stored. A second POST would mint a NEW
        # key and invalidate the live secret, so converge to a no-op. Use
        # rotate_s3_keys to deliberately roll the key.
        ctx.logger.info(
            "S3 access key already present for this instance (access_id=%s); skipping mint",
            existing_access_id,
        )
        return
    with _papi_for_cluster_target() as papi:
        body = papi.post(f"/platform/16/protocols/s3/keys/{username}")
    if not isinstance(body, dict):
        raise NonRecoverableError(f"S3 key mint returned unexpected payload: {type(body).__name__}")
    keys = body.get("keys") or {}
    access_id = keys.get("access_id")
    secret_key = keys.get("secret_key")
    if not access_id or not secret_key:
        raise NonRecoverableError("S3 key mint response missing access_id/secret_key")
    secret_store.create_or_update(secret_name, secret_key)
    rp["access_id"] = access_id
    rp["secret_access_key_secret_name"] = secret_name
    rp["principal_username"] = username
    rp["s3_endpoint"] = _s3_endpoint_from_props(p)
    rp["secret_key_timestamp"] = keys.get("secret_key_timestamp")
    # explicit assert: never leak the secret value
    assert "secret_access_key" not in rp, "regression: secret value leaked"
    ctx.instance.update()
    ctx.logger.info(
        "S3 access key minted for user %r (access_id=%s, secret_name=%s)",
        username,
        access_id,
        secret_name,
    )


@operation
def delete_s3_access_key(**kwargs):
    """Revoke server-side key (`DELETE /keys/{user}`) + delete DAP Secret."""
    username = ctx.instance.runtime_properties.get("principal_username")
    if not username:
        try:
            username = _resolve_username_for_key()
        except NonRecoverableError:
            username = None
    secret_name = (
        ctx.instance.runtime_properties.get("secret_access_key_secret_name") or _s3_secret_name()
    )
    if username:
        with _papi_for_cluster_target() as papi:
            try:
                papi.delete(
                    f"/platform/16/protocols/s3/keys/{username}",
                    expect_status=(404,),
                )
            except PapiError as e:
                if not _swallow_not_found(e):
                    raise NonRecoverableError(
                        f"delete_s3_access_key cluster-side failed: {e}"
                    ) from e
    SecretStore(logger=ctx.logger).delete(secret_name)
    for k in (
        "access_id",
        "secret_access_key_secret_name",
        "principal_username",
        "s3_endpoint",
        "secret_key_timestamp",
    ):
        ctx.instance.runtime_properties.pop(k, None)


# ======================================================================
# Snapshot


@operation
def create_snapshot(**kwargs):
    p = ctx.node.properties
    name = p["name"]
    path = p["path"]
    with _papi_for_cluster_target() as papi:
        current = find_snapshot(papi, name)
        if current is None:
            body: dict[str, Any] = {"name": name, "path": path}
            if p.get("expires"):
                body["expires"] = int(p["expires"])
            if p.get("alias"):
                body["alias"] = p["alias"]
            created = papi.post(
                "/platform/14/snapshot/snapshots",
                json_body=body,
            )
            snap_id = created.get("id") if isinstance(created, dict) else None
        else:
            snap_id = current.get("id")
    ctx.instance.runtime_properties["snapshot_name"] = name
    ctx.instance.runtime_properties["snapshot_id"] = snap_id
    ctx.instance.runtime_properties["snapshot_path"] = path
    ctx.instance.update()


@operation
def delete_snapshot(**kwargs):
    name = ctx.instance.runtime_properties.get("snapshot_name") or ctx.node.properties.get("name")
    with _papi_for_cluster_target() as papi:
        try:
            papi.delete(
                f"/platform/14/snapshot/snapshots/{name}",
                expect_status=(404,),
            )
        except PapiError as e:
            if not _swallow_not_found(e):
                raise NonRecoverableError(f"delete_snapshot failed: {e}") from e
    for k in ("snapshot_name", "snapshot_id", "snapshot_path"):
        ctx.instance.runtime_properties.pop(k, None)


# ======================================================================
# Quota


def _build_quota_body(p: dict) -> dict:
    body: dict[str, Any] = {
        "path": p["path"],
        "type": p.get("type") or "directory",
        "include_snapshots": bool(p.get("include_snapshots", False)),
        "enforced": bool(p.get("enforced", True)),
        "container": bool(p.get("container", True)),
    }
    if p.get("thresholds") is not None:
        body["thresholds"] = p["thresholds"]
    return body


@operation
def create_quota(**kwargs):
    p = dict(ctx.node.properties)
    path = p["path"]
    qtype = p.get("type") or "directory"
    with _papi_for_cluster_target() as papi:
        current = find_quota(papi, path, qtype)
        body = _build_quota_body(p)
        if current is None:
            created = papi.post("/platform/14/quota/quotas", json_body=body)
            quota_id = created.get("id") if isinstance(created, dict) else None
        else:
            quota_id = current.get("id")
            delta = diff_quota(current, body)
            if delta:
                papi.put(
                    f"/platform/14/quota/quotas/{quota_id}",
                    json_body=delta,
                )
    ctx.instance.runtime_properties["quota_id"] = quota_id
    ctx.instance.runtime_properties["quota_path"] = path
    ctx.instance.runtime_properties["quota_type"] = qtype
    ctx.instance.update()


@operation
def configure_quota(**kwargs):
    create_quota()


@operation
def delete_quota(**kwargs):
    quota_id = ctx.instance.runtime_properties.get("quota_id")
    if not quota_id:
        return
    with _papi_for_cluster_target() as papi:
        try:
            papi.delete(f"/platform/14/quota/quotas/{quota_id}", expect_status=(404,))
        except PapiError as e:
            if not _swallow_not_found(e):
                raise NonRecoverableError(f"delete_quota failed: {e}") from e
    for k in ("quota_id", "quota_path", "quota_type"):
        ctx.instance.runtime_properties.pop(k, None)
