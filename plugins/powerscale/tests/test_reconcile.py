"""Tests for find_* and diff_* helpers.

Each drift-aware resource covers three cases:
- ABSENT  -- find returns None, no PUT planned
- MATCHING  -- find returns the resource, diff is an empty dict
- DRIFTED  -- find returns the resource, diff is the minimal delta

``find_*`` is exercised through ``unittest.mock.MagicMock`` on the
PapiClient surface so no HTTP traffic is generated.
"""

from __future__ import annotations

import pytest

pytest.importorskip("powerscale_plugin", reason="powerscale_plugin not installed")

from unittest.mock import MagicMock

import pytest

from powerscale_plugin.papi import PapiError
from powerscale_plugin.reconcile import (
    diff_bucket,
    diff_nfs_export,
    diff_quota,
    diff_smb_share,
    ensure_namespace_path,
    find_bucket,
    find_nfs_export,
    find_s3_keys,
    find_smb_share,
    find_snapshot,
    find_user,
    role_has_member,
)


def _mock_papi():
    return MagicMock()


# ---------- users / roles ---------------------------------------------------


def test_find_user_returns_user_when_present():
    papi = _mock_papi()
    papi.get.return_value = {"users": [{"name": "monitor", "enabled": True}]}
    assert find_user(papi, "monitor")["enabled"] is True


def test_find_user_returns_none_on_404():
    papi = _mock_papi()
    papi.get.side_effect = PapiError(404, "AEC_NOT_FOUND", "x", "/p")
    assert find_user(papi, "ghost") is None


def test_find_user_reraises_other_errors():
    papi = _mock_papi()
    papi.get.side_effect = PapiError(500, "AEC_INTERNAL", "x", "/p")
    with pytest.raises(PapiError):
        find_user(papi, "monitor")


def test_role_has_member_true_when_listed():
    papi = _mock_papi()
    papi.get.return_value = {"roles": [{"id": "AuditAdmin", "members": [{"name": "monitor"}]}]}
    assert role_has_member(papi, "AuditAdmin", "monitor") is True


def test_role_has_member_false_when_absent():
    papi = _mock_papi()
    papi.get.return_value = {"roles": [{"id": "AuditAdmin", "members": []}]}
    assert role_has_member(papi, "AuditAdmin", "monitor") is False


# ---------- SMB shares -----------------------------------------------------


def _smb_current():
    return {
        "name": "dap-share",
        "path": "/ifs/dap/dap-share",
        "description": "dap-managed",
        "browsable": True,
        "read_only": False,
        "ntfs_acl_support": True,
        "permissions": [
            {
                "trustee": {"name": "Everyone", "type": "wellknown"},
                "permission": "read",
                "permission_type": "allow",
            }
        ],
    }


def test_diff_smb_share_no_drift():
    cur = _smb_current()
    des = _smb_current()
    assert diff_smb_share(cur, des) == {}


def test_diff_smb_share_detects_value_drift():
    cur = _smb_current()
    des = _smb_current()
    des["read_only"] = True
    des["description"] = "rotated"
    delta = diff_smb_share(cur, des)
    assert delta == {"read_only": True, "description": "rotated"}


def test_diff_smb_share_acl_set_semantics():
    cur = _smb_current()
    des = _smb_current()
    # Same set, different order → no drift
    des["permissions"] = list(reversed(des["permissions"]))
    assert diff_smb_share(cur, des) == {}
    # a new ACE means drift
    des["permissions"] = cur["permissions"] + [
        {
            "trustee": {"name": "Authenticated Users", "type": "wellknown"},
            "permission": "full",
            "permission_type": "allow",
        }
    ]
    assert "permissions" in diff_smb_share(cur, des)


def test_find_smb_share_returns_none_on_404():
    papi = _mock_papi()
    papi.get.side_effect = PapiError(404, "AEC_NOT_FOUND", "x", "/p")
    assert find_smb_share(papi, "missing") is None


# ---------- NFS exports ----------------------------------------------------


def _nfs_current():
    return {
        "id": 17,
        "paths": ["/ifs/dap/dap-share"],
        "description": "dap-managed",
        "read_only": False,
        "all_dirs": True,
        "clients": ["10.0.0.0/24"],
        "root_clients": [],
        "read_only_clients": [],
        "read_write_clients": [],
        "security_flavors": ["unix"],
    }


def test_diff_nfs_no_drift():
    assert diff_nfs_export(_nfs_current(), _nfs_current()) == {}


def test_diff_nfs_clients_drift_by_set():
    cur = _nfs_current()
    des = _nfs_current()
    des["clients"] = ["10.0.1.0/24"]
    delta = diff_nfs_export(cur, des)
    assert delta == {"clients": ["10.0.1.0/24"]}


def test_diff_nfs_clients_same_set_different_order():
    cur = _nfs_current()
    cur["clients"] = ["a", "b"]
    des = _nfs_current()
    des["clients"] = ["b", "a"]
    assert diff_nfs_export(cur, des) == {}


def test_diff_nfs_path_drift():
    cur = _nfs_current()
    des = _nfs_current()
    des["paths"] = ["/ifs/dap/new"]
    delta = diff_nfs_export(cur, des)
    assert delta == {"paths": ["/ifs/dap/new"]}


def test_find_nfs_export_matches_by_path_set():
    papi = _mock_papi()
    papi.get.return_value = {
        "exports": [
            {"id": 11, "paths": ["/ifs/a"]},
            {"id": 22, "paths": ["/ifs/b"]},
        ]
    }
    assert find_nfs_export(papi, ["/ifs/b"])["id"] == 22


def test_find_nfs_export_returns_none_when_no_match():
    papi = _mock_papi()
    papi.get.return_value = {"exports": []}
    assert find_nfs_export(papi, ["/ifs/missing"]) is None


# ---------- quotas ---------------------------------------------------------


def _quota_current():
    return {
        "id": "q-1",
        "path": "/ifs/dap",
        "type": "directory",
        "enforced": True,
        "container": True,
        "thresholds": {"hard": 100 * 1024 * 1024, "soft": 80 * 1024 * 1024},
    }


def test_diff_quota_no_drift():
    assert diff_quota(_quota_current(), _quota_current()) == {}


def test_diff_quota_threshold_change():
    cur = _quota_current()
    des = _quota_current()
    des["thresholds"]["hard"] = 200 * 1024 * 1024
    delta = diff_quota(cur, des)
    assert delta == {"thresholds": des["thresholds"]}


def test_diff_quota_enforced_change():
    cur = _quota_current()
    des = _quota_current()
    des["enforced"] = False
    assert diff_quota(cur, des) == {"enforced": False}


# ---------- S3 buckets -----------------------------------------------------


def _bucket_current():
    return {
        "name": "dap-bucket",
        "path": "/ifs/dap/buckets/dap-bucket",
        "owner": "tenant1",
        "object_acl_policy": "replace",
        "acl": [{"grantee": {"name": "tenant1", "type": "user"}, "permission": "FULL_CONTROL"}],
    }


def test_diff_bucket_no_drift():
    assert diff_bucket(_bucket_current(), _bucket_current()) == {}


def test_diff_bucket_acl_set_semantics():
    cur = _bucket_current()
    des = _bucket_current()
    des["acl"] = list(reversed(cur["acl"]))  # same set
    assert diff_bucket(cur, des) == {}
    des["acl"] = cur["acl"] + [
        {"grantee": {"name": "tenant2", "type": "user"}, "permission": "READ"}
    ]
    assert "acl" in diff_bucket(cur, des)


def test_diff_bucket_policy_change():
    cur = _bucket_current()
    des = _bucket_current()
    des["object_acl_policy"] = "deny"
    assert diff_bucket(cur, des) == {"object_acl_policy": "deny"}


def test_find_bucket_returns_none_on_404():
    papi = _mock_papi()
    papi.get.side_effect = PapiError(404, "AEC_NOT_FOUND", "x", "/p")
    assert find_bucket(papi, "missing") is None


# ---------- snapshots ------------------------------------------------------


def test_find_snapshot_returns_snap_when_present():
    papi = _mock_papi()
    papi.get.return_value = {"snapshots": [{"id": 42, "name": "nightly"}]}
    assert find_snapshot(papi, "nightly")["id"] == 42


def test_find_snapshot_returns_none_on_404():
    papi = _mock_papi()
    papi.get.side_effect = PapiError(404, "AEC_NOT_FOUND", "x", "/p")
    assert find_snapshot(papi, "missing") is None


# ---------- S3 keys --------------------------------------------------------


def test_find_s3_keys_returns_none_when_empty():
    papi = _mock_papi()
    papi.get.return_value = {"keys": {}}
    assert find_s3_keys(papi, "tenant1") is None


def test_find_s3_keys_returns_block_when_present():
    papi = _mock_papi()
    papi.get.return_value = {"keys": {"access_id": "1_tenant1_accid", "secret_key_timestamp": 1}}
    out = find_s3_keys(papi, "tenant1")
    assert out["access_id"] == "1_tenant1_accid"


# ---------- namespace mkdir ------------------------------------------------


def test_ensure_namespace_rejects_path_outside_ifs():
    papi = _mock_papi()
    with pytest.raises(ValueError):
        ensure_namespace_path(papi, "/tmp/foo")


def test_ensure_namespace_noop_on_root():
    papi = _mock_papi()
    ensure_namespace_path(papi, "/ifs")
    papi.request.assert_not_called()


def test_ensure_namespace_recursive_put():
    papi = _mock_papi()
    ensure_namespace_path(papi, "/ifs/dap/foo")
    args, kwargs = papi.request.call_args
    assert args[0] == "PUT"
    assert args[1] == "/namespace/ifs/dap/foo"
    assert kwargs["params"] == {"recursive": "true"}
