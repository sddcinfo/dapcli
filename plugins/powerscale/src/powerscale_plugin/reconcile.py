"""Reconcile-first helpers.

``find_*`` returns the current OneFS resource (dict) or ``None`` when
absent. ``diff_*`` returns the minimal PUT body required to converge
``current`` toward ``desired``  -- an empty dict means "no drift, no PUT".

These two layers let every mutating operation read-then-act:

    current = find_smb_share(papi, name)
    if current is None:
        papi.post(..., json_body=desired_body)
    else:
        delta = diff_smb_share(current, desired)
        if delta:
            papi.put(..., json_body=delta)

The same shape is used by ``tasks.py``. Tests cover (absent / matching
/ drifted) for each drift-aware resource.
"""

from __future__ import annotations

from typing import Any

from .papi import PapiClient, PapiError

# ----------------------------------------------------------------------
# users / roles


def find_user(papi: PapiClient, name: str) -> dict | None:
    """Local-user lookup. ``None`` when the user does not exist."""
    try:
        body = papi.get(f"/platform/15/auth/users/{name}")
    except PapiError as e:
        if e.code == "AEC_NOT_FOUND":
            return None
        raise
    users = body.get("users") if isinstance(body, dict) else None
    if isinstance(users, list) and users:
        return users[0]
    return None


def role_has_member(papi: PapiClient, role: str, name: str) -> bool:
    try:
        body = papi.get(f"/platform/15/auth/roles/{role}")
    except PapiError as e:
        if e.code == "AEC_NOT_FOUND":
            return False
        raise
    roles = body.get("roles") if isinstance(body, dict) else None
    if not (isinstance(roles, list) and roles):
        return False
    members = roles[0].get("members") or []
    return any(isinstance(m, dict) and m.get("name") == name for m in members)


# ----------------------------------------------------------------------
# SMB shares


def find_smb_share(papi: PapiClient, name: str, zone: str = "System") -> dict | None:
    try:
        body = papi.get(
            f"/platform/7/protocols/smb/shares/{name}",
            params={"zone": zone},
        )
    except PapiError as e:
        if e.code == "AEC_NOT_FOUND":
            return None
        raise
    shares = body.get("shares") if isinstance(body, dict) else None
    if isinstance(shares, list) and shares:
        return shares[0]
    return None


_SMB_DRIFT_FIELDS = (
    "path",
    "description",
    "browsable",
    "read_only",
    "create_permissions",
    "directory_create_mask",
    "file_create_mask",
    "csc_policy",
    "access_based_enumeration",
    "ntfs_acl_support",
)


def diff_smb_share(current: dict, desired: dict) -> dict:
    """Return the minimal PUT body. Empty dict = converged."""
    delta: dict[str, Any] = {}
    for k in _SMB_DRIFT_FIELDS:
        if k in desired and desired[k] != current.get(k):
            delta[k] = desired[k]
    if "permissions" in desired and _norm_acl(desired["permissions"]) != _norm_acl(
        current.get("permissions") or []
    ):
        delta["permissions"] = desired["permissions"]
    return delta


def _norm_acl(acl: list[dict]) -> list[tuple]:
    """ACLs compare by set semantics; element ordering is not significant."""
    canon = []
    for item in acl or []:
        if not isinstance(item, dict):
            continue
        canon.append(
            (
                (item.get("trustee") or {}).get("name"),
                (item.get("trustee") or {}).get("type"),
                item.get("permission"),
                item.get("permission_type"),
            )
        )
    return sorted(canon, key=lambda t: tuple("" if x is None else str(x) for x in t))


# ----------------------------------------------------------------------
# NFS exports


def find_nfs_export(
    papi: PapiClient,
    paths: list[str],
    zone: str = "System",
) -> dict | None:
    """Exports are id-keyed on OneFS; matched by exact ``paths`` set."""
    body = papi.get("/platform/4/protocols/nfs/exports", params={"zone": zone})
    exports = body.get("exports") or [] if isinstance(body, dict) else []
    want = sorted(paths or [])
    for e in exports:
        if sorted(e.get("paths") or []) == want:
            return e
    return None


_NFS_DRIFT_FIELDS = (
    "description",
    "read_only",
    "all_dirs",
    "case_insensitive",
    "case_preserving",
    "directory_transfer_size",
    "encoding",
    "name_max_size",
    "no_truncate",
    "return_32bit_file_ids",
    "security_flavors",
    "snapshot",
    "symlinks",
    "time_delta",
)
_NFS_SET_FIELDS = ("clients", "root_clients", "read_only_clients", "read_write_clients")


def diff_nfs_export(current: dict, desired: dict) -> dict:
    delta: dict[str, Any] = {}
    for k in _NFS_DRIFT_FIELDS:
        if k in desired and desired[k] != current.get(k):
            delta[k] = desired[k]
    for k in _NFS_SET_FIELDS:
        if k in desired and sorted(desired[k] or []) != sorted(current.get(k) or []):
            delta[k] = desired[k]
    if "paths" in desired and sorted(desired["paths"] or []) != sorted(current.get("paths") or []):
        delta["paths"] = desired["paths"]
    return delta


# ----------------------------------------------------------------------
# quotas


def find_quota(
    papi: PapiClient,
    path: str,
    quota_type: str = "directory",
) -> dict | None:
    body = papi.get(
        "/platform/14/quota/quotas",
        params={"path": path, "type": quota_type},
    )
    quotas = body.get("quotas") or [] if isinstance(body, dict) else []
    return quotas[0] if quotas else None


def diff_quota(current: dict, desired: dict) -> dict:
    delta: dict[str, Any] = {}
    if "enforced" in desired and desired["enforced"] != current.get("enforced"):
        delta["enforced"] = desired["enforced"]
    if "container" in desired and desired["container"] != current.get("container"):
        delta["container"] = desired["container"]
    if "thresholds" in desired:
        cur_t = current.get("thresholds") or {}
        des_t = desired["thresholds"] or {}
        drifted = False
        for k in ("hard", "soft", "advisory", "soft_grace"):
            if k in des_t and des_t[k] != cur_t.get(k):
                drifted = True
                break
        if drifted:
            delta["thresholds"] = des_t
    return delta


# ----------------------------------------------------------------------
# S3 buckets


def find_bucket(papi: PapiClient, name: str, zone: str = "System") -> dict | None:
    try:
        body = papi.get(
            f"/platform/16/protocols/s3/buckets/{name}",
            params={"zone": zone},
        )
    except PapiError as e:
        if e.code == "AEC_NOT_FOUND":
            return None
        raise
    buckets = body.get("buckets") if isinstance(body, dict) else None
    if isinstance(buckets, list) and buckets:
        return buckets[0]
    return None


_BUCKET_DRIFT_FIELDS = (
    "description",
    "object_acl_policy",
)


def diff_bucket(current: dict, desired: dict) -> dict:
    delta: dict[str, Any] = {}
    for k in _BUCKET_DRIFT_FIELDS:
        if k in desired and desired[k] != current.get(k):
            delta[k] = desired[k]
    if "acl" in desired and _norm_bucket_acl(desired["acl"]) != _norm_bucket_acl(
        current.get("acl") or []
    ):
        delta["acl"] = desired["acl"]
    return delta


def _norm_bucket_acl(acl: list[dict]) -> list[tuple]:
    canon = []
    for item in acl or []:
        if not isinstance(item, dict):
            continue
        canon.append(
            (
                (item.get("grantee") or {}).get("name"),
                (item.get("grantee") or {}).get("type"),
                item.get("permission"),
            )
        )
    return sorted(canon, key=lambda t: tuple("" if x is None else str(x) for x in t))


# ----------------------------------------------------------------------
# snapshots


def find_snapshot(papi: PapiClient, name: str) -> dict | None:
    try:
        body = papi.get(f"/platform/14/snapshot/snapshots/{name}")
    except PapiError as e:
        if e.code == "AEC_NOT_FOUND":
            return None
        raise
    snaps = body.get("snapshots") if isinstance(body, dict) else None
    if isinstance(snaps, list) and snaps:
        return snaps[0]
    return None


# ----------------------------------------------------------------------
# S3 keys (admin endpoint)


def find_s3_keys(papi: PapiClient, username: str) -> dict | None:
    """Returns the ``keys`` block, or ``None`` if no keys exist for the user.

    OneFS returns ``{"keys": {}}`` when no keys exist for the user, and
    ``{"keys": {"access_id": "...", ...}}`` when a key has been minted.
    """
    body = papi.get(f"/platform/16/protocols/s3/keys/{username}")
    keys = body.get("keys") if isinstance(body, dict) else None
    if isinstance(keys, dict) and keys.get("access_id"):
        return keys
    return None


# ----------------------------------------------------------------------
# filesystem namespace


def ensure_namespace_path(
    papi: PapiClient,
    path: str,
    *,
    mode: str = "0755",
) -> None:
    """Recursively create ``path`` under /ifs. Idempotent."""
    if not path or (path != "/ifs" and not path.startswith("/ifs/")):
        raise ValueError(f"path must live under /ifs (got {path!r})")
    rel = path[len("/ifs") :].lstrip("/")
    if not rel:
        return
    if ".." in rel.split("/"):
        raise ValueError(f"path must not contain '..' segments (got {path!r})")
    papi.request(
        "PUT",
        f"/namespace/ifs/{rel}",
        params={"recursive": "true"},
        json_body={},
        expect_status=(200, 201, 204, 409),
    )
