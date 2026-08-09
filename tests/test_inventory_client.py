"""Hermetic tests for :mod:`dap.inventory.client`."""

from __future__ import annotations

from unittest.mock import patch

import httpx

from dap.bootstrap import BootstrapResult
from dap.config import ClusterConfig
from dap.inventory import BmcEndpoint, list_endpoints, onboard_bmc

CFG = ClusterConfig(
    name="ut",
    portal_url="https://dap-portal.example.com",
    orchestrator_url="https://dap-orchestrator.example.com",
    realm="00000000-0000-0000-0000-000000000001",
    org_id="00000000-0000-0000-0000-000000000001",
)
ADMIN = BootstrapResult(
    client_id="00000000-0000-0000-0000-000000000010",
    client_secret="plaintext",
    role_id="00000000-0000-0000-0000-000000000011",
    role_name="Administrator",
    cluster="ut",
)


def test_list_endpoints_returns_results_array() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "/api/v1/oidc/token" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "access_token": "h.e30.s",
                    "token_type": "Bearer",
                    "expires_in": 1800,
                },
            )
        return httpx.Response(
            200,
            json={
                "results": [{"id": "abc", "name": "node1", "address": "https://10.0.0.10"}],
            },
        )

    transport = httpx.MockTransport(handler)
    _OrigClient = httpx.Client

    def _client_factory(**kw):
        kw.pop("transport", None)
        return _OrigClient(transport=transport, **kw)

    with (
        patch("dap.auth.token.httpx.Client", _client_factory),
        patch("dap.inventory.client.httpx.Client", _client_factory),
    ):
        rows = list_endpoints(CFG, admin=ADMIN)
    assert rows == [{"id": "abc", "name": "node1", "address": "https://10.0.0.10"}]


def test_onboard_bmc_uses_patch_when_address_already_present() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if "/api/v1/oidc/token" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "access_token": "h.e30.s",
                    "token_type": "Bearer",
                    "expires_in": 1800,
                },
            )
        captured["method"] = request.method
        captured["url"] = str(request.url)
        return httpx.Response(200, json={"id": "existing-row-id"})

    transport = httpx.MockTransport(handler)
    _OrigClient = httpx.Client

    def _client_factory(**kw):
        kw.pop("transport", None)
        return _OrigClient(transport=transport, **kw)

    with (
        patch("dap.auth.token.httpx.Client", _client_factory),
        patch("dap.inventory.client.httpx.Client", _client_factory),
    ):
        bmc = BmcEndpoint(hostname="node1", ip="10.0.0.10", username="admin", password="x", vendor="Generic")
        existing = [{"id": "existing-row-id", "address": "https://10.0.0.10"}]
        onboard_bmc(CFG, bmc, admin=ADMIN, existing=existing)
    assert captured["method"] == "PATCH"
    assert captured["url"].endswith("/api/v2/endpoints/existing-row-id")


def test_onboard_bmc_uses_post_for_new_address() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if "/api/v1/oidc/token" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "access_token": "h.e30.s",
                    "token_type": "Bearer",
                    "expires_in": 1800,
                },
            )
        captured["method"] = request.method
        captured["url"] = str(request.url)
        return httpx.Response(201, json={"id": "new-row-id"})

    transport = httpx.MockTransport(handler)
    _OrigClient = httpx.Client

    def _client_factory(**kw):
        kw.pop("transport", None)
        return _OrigClient(transport=transport, **kw)

    with (
        patch("dap.auth.token.httpx.Client", _client_factory),
        patch("dap.inventory.client.httpx.Client", _client_factory),
    ):
        bmc = BmcEndpoint(hostname="node1", ip="10.0.0.10", username="admin", password="x", vendor="Generic")
        onboard_bmc(CFG, bmc, admin=ADMIN, existing=[])
    assert captured["method"] == "POST"
    assert captured["url"].endswith("/api/v2/endpoints")
