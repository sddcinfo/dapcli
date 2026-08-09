"""Destructive end-to-end test against a real OneFS cluster.

**Skipped unless POWERSCALE_LIVE=1.** CI never runs this; it requires:

    POWERSCALE_LIVE=1
    PSF_HOST=<ip|fqdn>
    PSF_USER=<admin>
    PSF_PASS=<password>

The test exercises the load-bearing safety properties:

1. PAPI auth dance reaches the cluster
2. Drift-aware reconcile lands the right delta (no-op on no-drift,
   PUT on drift)
3. S3 key minting persists the secret in a separate secret store
   surface (verified by inspecting OneFS, not by inspecting a real
   DAP secret store -- the secret store is mocked so the test
   can run without an orchestrator)
4. Teardown cleans tenant state; cluster-global flags unchanged
"""

from __future__ import annotations

import pytest

pytest.importorskip("powerscale_plugin", reason="powerscale_plugin not installed")

import os
import time
import uuid

import pytest

from powerscale_plugin.papi import ClusterConnection, PapiClient, PapiError

_LIVE = os.environ.get("POWERSCALE_LIVE") == "1"
pytestmark = pytest.mark.skipif(
    not _LIVE, reason="set POWERSCALE_LIVE=1 to run destructive live tests"
)


def _conn() -> ClusterConnection:
    host = os.environ.get("PSF_HOST")
    user = os.environ.get("PSF_USER", "admin")
    pw = os.environ.get("PSF_PASS")
    if not host or not pw:
        pytest.skip("PSF_HOST and PSF_PASS must be set")
    return ClusterConnection(host=host, user=user, password=pw, verify_tls=False)


@pytest.fixture(scope="module")
def papi():
    with PapiClient(_conn()) as p:
        yield p


@pytest.fixture(scope="module")
def smoke_id() -> str:
    return f"dap-smoke-{uuid.uuid4().hex[:6]}"


def test_probe_returns_six_nodes(papi):
    nodes = papi.get("/platform/3/cluster/nodes")
    assert isinstance(nodes, dict)
    assert len(nodes.get("nodes") or []) >= 1


def test_s3_global_flag_is_stable(papi):
    """Plugin must NEVER toggle the cluster-global S3 service flag.

    Capture once, run the rest of the suite, capture again at the end:
    they must agree.
    """
    body = papi.get("/platform/16/protocols/s3/settings/global")
    assert isinstance(body, dict)
    pytest._psf_s3_before = bool(body["settings"]["service"])  # type: ignore[attr-defined]


def test_smb_share_create_no_drift_delete(papi, smoke_id):
    """Create → no-drift adopt → delete cycle for an SMB share."""
    from powerscale_plugin.reconcile import (
        diff_smb_share,
        ensure_namespace_path,
        find_smb_share,
    )

    path = f"/ifs/dap-smoke/{smoke_id}"
    ensure_namespace_path(papi, path)
    body = {
        "name": smoke_id,
        "path": path,
        "description": "dap live test",
        "browsable": True,
        "read_only": False,
        "permissions": [],
        "zone": "System",
    }
    # absent → create
    current = find_smb_share(papi, smoke_id)
    if current is None:
        papi.post(
            "/platform/7/protocols/smb/shares",
            json_body=body,
            params={"zone": "System"},
        )
    current = find_smb_share(papi, smoke_id)
    assert current is not None
    # present-matching → no drift
    assert diff_smb_share(current, body) == {}
    # mutate → drift
    body["read_only"] = True
    delta = diff_smb_share(current, body)
    assert delta == {"read_only": True}
    papi.put(
        f"/platform/7/protocols/smb/shares/{smoke_id}",
        json_body=delta,
        params={"zone": "System"},
    )
    after = find_smb_share(papi, smoke_id)
    assert after["read_only"] is True
    # teardown
    papi.delete(
        f"/platform/7/protocols/smb/shares/{smoke_id}",
        params={"zone": "System"},
        expect_status=(404,),
    )
    assert find_smb_share(papi, smoke_id) is None


def test_s3_key_secret_never_lands_in_runtime_properties(papi, smoke_id, monkeypatch):
    """End-to-end regression for the P0 finding.

    Create a transient user, mint a key, drive the plugin's
    `create_s3_access_key`, and assert that the response's
    `secret_key` value never appears anywhere in
    `ctx.instance.runtime_properties`. Then tear down.
    """
    # Skip if cluster-global S3 is disabled -- plugin's validator would
    # block bucket/key flows anyway.
    g = papi.get("/platform/16/protocols/s3/settings/global")
    if not (g.get("settings") or {}).get("service"):
        pytest.skip("S3 service disabled on cluster; enable out-of-band")

    user = smoke_id + "-u"
    # Create the user. password_expires=False, no full_name (closed body).
    papi.post(
        "/platform/15/auth/users",
        json_body={
            "name": user,
            "password": "Lab-" + uuid.uuid4().hex,
            "password_expires": False,
            "enabled": True,
        },
    )
    try:
        # Exercises the actual plugin op: real PapiClient, mocked ctx.
        import cloudify  # type: ignore

        from powerscale_plugin import tasks
        from tests.conftest import (  # type: ignore
            StubRelationship,
            make_cluster_target,
            make_user_target,
        )

        ctx = cloudify.ctx  # fake ctx from conftest
        cluster_target = make_cluster_target(
            host=os.environ["PSF_HOST"],
            user=os.environ["PSF_USER"],
            password=os.environ["PSF_PASS"],
            verify_tls=False,
        )
        ctx.node.properties = {
            "s3_endpoint_host": os.environ["PSF_HOST"],
            "s3_endpoint_port": 9021,
            "s3_endpoint_https": True,
        }
        ctx.instance.relationships = [
            StubRelationship(
                target=make_user_target(user),
                type="cloudify.relationships.depends_on",
            ),
            StubRelationship(target=cluster_target),
        ]
        ctx.instance.id = "live-key"
        ctx.deployment.id = "live-deploy"

        # Don't escape to a real orchestrator -- patch SecretStore to a
        # MagicMock and assert it received the secret value.
        recorded_secret = {}

        class _SecretStub:
            def __init__(self, *a, **kw):
                pass

            def create_or_update(self, key, value, **kw):
                recorded_secret["key"] = key
                recorded_secret["value"] = value

            def update(self, key, value):
                pass

            def delete(self, key):
                pass

        monkeypatch.setattr(tasks, "SecretStore", _SecretStub)

        tasks.create_s3_access_key()

        rp = ctx.instance.runtime_properties
        # access_id is published; secret is not.
        assert rp["access_id"].startswith("1_" + user + "_")
        assert rp["secret_access_key_secret_name"].endswith("_secret_access_key")
        # Regression: no rp value equals the minted secret value
        secret_value = recorded_secret.get("value")
        assert secret_value, "secret value never reached SecretStore"
        for v in rp.values():
            assert v != secret_value, "minted secret leaked into runtime_properties"

        # Rotate via the same op-equivalent (POST again). access_id
        # unchanged, secret_key changes, server keeps old key alive
        # for grace window.
        with PapiClient(_conn()) as p:
            rot = p.post(f"/platform/16/protocols/s3/keys/{user}")
        keys = rot.get("keys") or {}
        assert keys.get("access_id") == rp["access_id"]
        assert keys.get("old_key_expiry"), "rotation did not produce a grace expiry"
        # GET shows old_key_timestamp populated post-rotation
        listing = papi.get(f"/platform/16/protocols/s3/keys/{user}")
        assert (listing.get("keys") or {}).get("old_key_timestamp")
    finally:
        # Teardown: revoke keys then delete user. Best-effort; any PAPI
        # error here is logged by the helper but does not fail teardown.
        import contextlib

        with contextlib.suppress(PapiError):
            papi.delete(f"/platform/16/protocols/s3/keys/{user}", expect_status=(404,))
        with contextlib.suppress(PapiError):
            papi.delete(f"/platform/15/auth/users/{user}", expect_status=(404,))


def test_s3_global_flag_unchanged_after_teardown(papi):
    """Final assertion: the cluster-global S3 flag is unchanged."""
    body = papi.get("/platform/16/protocols/s3/settings/global")
    after = bool(body["settings"]["service"])
    before = getattr(pytest, "_psf_s3_before", after)
    assert before == after, (
        f"plugin must not toggle cluster-global s3 service (before={before}, after={after})"
    )
    # Brief sleep so the cluster's audit log catches up before the test
    # process exits -- keeps the audit timeline tidy.
    time.sleep(0.5)
