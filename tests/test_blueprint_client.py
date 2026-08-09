"""Hermetic tests for :mod:`dap.blueprint.client`.

These lock in the load-bearing API contract on the orchestrator's
`/api/v3.1/*` surface, every detail of which took an evening of
probing against a live cluster to discover.
"""

from __future__ import annotations

import json
import tarfile
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from dap.blueprint.client import (
    _tar_blueprint,
    create_deployment,
    delete_blueprint,
    execute_workflow,
    fetch_runtime_properties,
    latest_execution,
    list_blueprints,
    redact_runtime_properties,
    upload_blueprint,
    wait_execution,
)
from dap.bootstrap import BootstrapResult
from dap.config import ClusterConfig

CFG = ClusterConfig(
    name="ut",
    portal_url="https://dap-portal.example.com",
    orchestrator_url="https://dap-orchestrator.example.com",
    realm="00000000-0000-0000-0000-000000000001",
    org_id="00000000-0000-0000-0000-000000000001",
)
ADMIN = BootstrapResult(
    client_id="00000000-0000-0000-0000-000000000010",
    client_secret="plaintext-test-value",
    role_id="",
    role_name="Administrator",
    cluster="ut",
)


def _mk_transport(handler):
    """Wrap *handler* in a MockTransport that also handles the OIDC
    token mint that runs before every orchestrator call.
    """

    def outer(request: httpx.Request) -> httpx.Response:
        if "/api/v1/oidc/token" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "access_token": "head.eyJyb2xlcyI6W119.sig",
                    "token_type": "Bearer",
                    "expires_in": 1800,
                },
            )
        return handler(request)

    return httpx.MockTransport(outer)


def _patch_factory(transport):
    _OrigClient = httpx.Client

    def factory(**kw):
        kw.pop("transport", None)
        return _OrigClient(transport=transport, **kw)

    return factory


def _no_sleep():
    """Patch time.sleep in the blueprint module to a no-op."""
    return patch("dap.blueprint.client.time.sleep", lambda _: None)


# ---------------------------------------------------------------- _tar_blueprint


def test_tar_blueprint_roots_at_source_dir_name(tmp_path: Path) -> None:
    src = tmp_path / "my-bp"
    src.mkdir()
    (src / "blueprint.yaml").write_text("foo: bar\n")
    tar = _tar_blueprint(src)
    try:
        with tarfile.open(tar) as tf:
            names = tf.getnames()
        assert all(n.startswith("my-bp") for n in names), (
            f"tar must root at source-dir name; flat tars fail; got {names}"
        )
    finally:
        tar.unlink(missing_ok=True)


def test_tar_blueprint_rejects_missing_dir(tmp_path: Path) -> None:
    from dap.errors import DapError

    with pytest.raises(DapError, match="does not exist"):
        _tar_blueprint(tmp_path / "missing")


# ---------------------------------------------------------------- upload


def test_upload_uses_multipart_with_params_and_blueprint_archive(
    tmp_path: Path,
) -> None:
    src = tmp_path / "my-bp"
    src.mkdir()
    (src / "blueprint.yaml").write_text("foo: bar\n")

    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT" and "/api/v3.1/blueprints/" in str(request.url):
            captured["url"] = str(request.url)
            captured["content_type"] = request.headers.get("Content-Type", "")
            captured["body"] = request.content
            return httpx.Response(
                201,
                json={
                    "id": "my-bp",
                    "state": "pending",
                },
            )
        # wait_blueprint_uploaded poll
        return httpx.Response(
            200,
            json={
                "id": "my-bp",
                "state": "uploaded",
                "main_file_name": "blueprint.yaml",
            },
        )

    transport = _mk_transport(handler)
    factory = _patch_factory(transport)

    with _no_sleep(), patch("dap.auth.token.httpx.Client", factory), patch("dap.orch_client.httpx.Client", factory):
        body = upload_blueprint(
            CFG,
            src,
            "my-bp",
            "blueprint.yaml",
            admin=ADMIN,
        )

    assert body["state"] == "uploaded"
    # The wire body must be a multipart/form-data with params + blueprint_archive.
    assert captured["content_type"].startswith("multipart/form-data"), (
        f"upload MUST be multipart; got {captured['content_type']!r}"
    )
    raw = captured["body"]
    # Both field names must appear in the multipart payload, in the
    # order that DAP's validator requires.
    params_pos = raw.find(b'name="params"')
    archive_pos = raw.find(b'name="blueprint_archive"')
    assert params_pos >= 0, "multipart MUST include a `params` form field"
    assert archive_pos >= 0, (
        "multipart MUST include a `blueprint_archive` file field; "
        "any other name (archive/file/resource/content) 400s with "
        "archive-missing"
    )
    assert params_pos < archive_pos, "params field must precede blueprint_archive (verified live)"
    # The params JSON must carry application_file_name + visibility.
    assert b'"application_file_name": "blueprint.yaml"' in raw
    assert b'"visibility": "tenant"' in raw


def test_upload_raises_on_failed_uploading_state(tmp_path: Path) -> None:
    src = tmp_path / "my-bp"
    src.mkdir()
    (src / "blueprint.yaml").write_text("foo: bar\n")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            return httpx.Response(
                201,
                json={
                    "id": "my-bp",
                    "state": "pending",
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "my-bp",
                "state": "failed_uploading",
                "error": "the parser hated your yaml",
            },
        )

    transport = _mk_transport(handler)
    factory = _patch_factory(transport)
    from dap.errors import DapError

    with _no_sleep(), patch("dap.auth.token.httpx.Client", factory), patch("dap.orch_client.httpx.Client", factory):
        with pytest.raises(DapError, match="the parser hated your yaml"):
            upload_blueprint(CFG, src, "my-bp", "blueprint.yaml", admin=ADMIN)


# ---------------------------------------------------------------- list / delete


def test_list_blueprints_returns_items() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "items": [
                    {"id": "hello", "state": "uploaded", "main_file_name": "b.yaml"},
                ],
            },
        )

    transport = _mk_transport(handler)
    factory = _patch_factory(transport)

    with patch("dap.auth.token.httpx.Client", factory), patch("dap.orch_client.httpx.Client", factory):
        rows = list_blueprints(CFG, admin=ADMIN)
    assert rows == [
        {"id": "hello", "state": "uploaded", "main_file_name": "b.yaml"},
    ]


def test_delete_blueprint_passes_force_query_param() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        return httpx.Response(204)

    transport = _mk_transport(handler)
    factory = _patch_factory(transport)

    with patch("dap.auth.token.httpx.Client", factory), patch("dap.orch_client.httpx.Client", factory):
        delete_blueprint(CFG, "hello", admin=ADMIN, force=True)
    assert "force=true" in captured["url"]


# ---------------------------------------------------------------- deployment


def test_create_deployment_sends_blueprint_id_and_inputs() -> None:
    captured: dict = {}
    calls = {"deps_seen": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.method == "PUT" and "/api/v3.1/deployments/" in url:
            captured["put_body"] = json.loads(request.content)
            return httpx.Response(201, json={"id": "d1"})
        # wait_deployment_created polls executions
        calls["deps_seen"] += 1
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "exec-create",
                        "status": "terminated",
                    }
                ]
            },
        )

    transport = _mk_transport(handler)
    factory = _patch_factory(transport)

    with _no_sleep(), patch("dap.auth.token.httpx.Client", factory), patch("dap.orch_client.httpx.Client", factory):
        create_deployment(
            CFG,
            "d1",
            "hello",
            {"greeting": "hi"},
            admin=ADMIN,
        )
    assert captured["put_body"]["blueprint_id"] == "hello"
    assert captured["put_body"]["inputs"] == {"greeting": "hi"}
    assert captured["put_body"]["visibility"] == "tenant"


# ---------------------------------------------------------------- execute / wait


def test_execute_workflow_posts_body_with_force_default_false() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(201, json={"id": "exec-1", "status": "pending"})

    transport = _mk_transport(handler)
    factory = _patch_factory(transport)

    with patch("dap.auth.token.httpx.Client", factory), patch("dap.orch_client.httpx.Client", factory):
        exe = execute_workflow(CFG, "d1", "install", admin=ADMIN)
    assert exe["id"] == "exec-1"
    assert captured["body"] == {
        "deployment_id": "d1",
        "workflow_id": "install",
        "force": False,
    }


def test_wait_execution_returns_terminated() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "exec-1",
                "status": "terminated",
            },
        )

    transport = _mk_transport(handler)
    factory = _patch_factory(transport)

    with _no_sleep(), patch("dap.auth.token.httpx.Client", factory), patch("dap.orch_client.httpx.Client", factory):
        out = wait_execution(CFG, "exec-1", admin=ADMIN, timeout=10)
    assert out["status"] == "terminated"


def test_wait_execution_raises_on_failed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "exec-1",
                "status": "failed",
                "error_message": "playbook blew up",
            },
        )

    transport = _mk_transport(handler)
    factory = _patch_factory(transport)
    from dap.errors import DapError

    with _no_sleep(), patch("dap.auth.token.httpx.Client", factory), patch("dap.orch_client.httpx.Client", factory):
        with pytest.raises(DapError, match="playbook blew up"):
            wait_execution(CFG, "exec-1", admin=ADMIN, timeout=10)


def test_latest_execution_returns_first_item_or_none() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "exec-newest",
                        "workflow_id": "install",
                        "status": "terminated",
                        "created_at": "2026-05-20T00:00:00Z",
                    },
                ]
            },
        )

    transport = _mk_transport(handler)
    factory = _patch_factory(transport)

    with patch("dap.auth.token.httpx.Client", factory), patch("dap.orch_client.httpx.Client", factory):
        exe = latest_execution(CFG, "d1", admin=ADMIN)
    assert exe is not None
    assert exe["id"] == "exec-newest"


def test_fetch_runtime_properties_returns_items() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "items": [
                    {"id": "hello_abc", "node_id": "hello", "runtime_properties": {"dap_hello_greeting": "hi"}},
                ]
            },
        )

    transport = _mk_transport(handler)
    factory = _patch_factory(transport)

    with patch("dap.auth.token.httpx.Client", factory), patch("dap.orch_client.httpx.Client", factory):
        nodes = fetch_runtime_properties(CFG, "d1", admin=ADMIN)
    assert nodes[0]["runtime_properties"]["dap_hello_greeting"] == "hi"


# ---------------------------------------------------------------- redaction


def test_redact_runtime_properties_masks_secret_keys() -> None:
    rp = {
        "bmc_password": "should-not-appear",
        "client_secret": "should-not-appear",
        "auth_token": "should-not-appear",
        "private_key": "should-not-appear",
        "manufacturer": "vendor-X",
        "model": "SYS-X",
        "nested": {
            "password": "deep-should-not-appear",
            "power_state": "On",
        },
        "list_payload": [
            {"api_key": "deep-list", "host": "10.0.0.10"},
        ],
    }
    out = redact_runtime_properties(rp)
    assert out["bmc_password"] == "<redacted>"
    assert out["client_secret"] == "<redacted>"
    assert out["auth_token"] == "<redacted>"
    assert out["private_key"] == "<redacted>"
    assert out["manufacturer"] == "vendor-X"
    assert out["model"] == "SYS-X"
    assert out["nested"]["password"] == "<redacted>"
    assert out["nested"]["power_state"] == "On"
    assert out["list_payload"][0]["api_key"] == "<redacted>"
    assert out["list_payload"][0]["host"] == "10.0.0.10"
