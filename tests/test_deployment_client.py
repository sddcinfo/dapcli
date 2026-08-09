"""Hermetic tests for :mod:`dap.deployment.client`."""

from __future__ import annotations

from unittest.mock import patch

import httpx
import pytest

from dap.bootstrap import BootstrapResult
from dap.config import ClusterConfig
from dap.deployment.client import delete_deployment, list_deployments
from dap.errors import DapError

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


def test_list_deployments_returns_items() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "items": [
                    {"id": "hello-1", "blueprint_id": "hello"},
                ]
            },
        )

    transport = _mk_transport(handler)
    factory = _patch_factory(transport)

    with patch("dap.auth.token.httpx.Client", factory), patch("dap.orch_client.httpx.Client", factory):
        rows = list_deployments(CFG, admin=ADMIN)
    assert rows == [{"id": "hello-1", "blueprint_id": "hello"}]


def test_delete_deployment_force_adds_query_params() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        return httpx.Response(204)

    transport = _mk_transport(handler)
    factory = _patch_factory(transport)

    with patch("dap.auth.token.httpx.Client", factory), patch("dap.orch_client.httpx.Client", factory):
        delete_deployment(CFG, "hello-1", admin=ADMIN, force=True)
    assert "force=true" in captured["url"]
    assert "delete_logs=true" in captured["url"]


def test_delete_deployment_swallows_404() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    transport = _mk_transport(handler)
    factory = _patch_factory(transport)

    with patch("dap.auth.token.httpx.Client", factory), patch("dap.orch_client.httpx.Client", factory):
        delete_deployment(CFG, "missing", admin=ADMIN)


def test_delete_deployment_non_2xx_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="busy")

    transport = _mk_transport(handler)
    factory = _patch_factory(transport)

    with patch("dap.auth.token.httpx.Client", factory), patch("dap.orch_client.httpx.Client", factory):
        with pytest.raises(DapError, match="delete deployment"):
            delete_deployment(CFG, "hello-1", admin=ADMIN)
