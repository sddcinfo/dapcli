"""Hermetic tests for :mod:`dap.secrets.client`.

The DAP Secret store contract is critical: `is_hidden_value=true`
combined with `update_if_exists=true` is what keeps BMC passwords
encrypted server-side and lets re-runs rotate the value.
"""

from __future__ import annotations

import json
from unittest.mock import patch

import httpx
import pytest

from dap.bootstrap import BootstrapResult
from dap.config import ClusterConfig
from dap.errors import DapError
from dap.secrets.client import (
    delete_secret,
    get_secret_meta,
    list_secrets,
    upsert_secret,
)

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


def test_upsert_secret_sets_hidden_and_update_if_exists() -> None:
    """Locked-in contract: re-running upsert with a fresh value
    rotates the secret in place (no 409), and the orchestrator's
    REST API refuses to return the plaintext on GET.
    """
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "key": "dap_bmc_password",
                "is_hidden_value": True,
            },
        )

    transport = _mk_transport(handler)
    factory = _patch_factory(transport)

    with patch("dap.auth.token.httpx.Client", factory), patch("dap.orch_client.httpx.Client", factory):
        upsert_secret(CFG, "dap_bmc_password", "test-value", admin=ADMIN)

    assert captured["url"].endswith("/api/v3.1/secrets/dap_bmc_password")
    assert captured["body"]["update_if_exists"] is True, (
        "MUST set update_if_exists=true so the second call rotates instead of 409-ing"
    )
    assert captured["body"]["is_hidden_value"] is True, (
        "MUST set is_hidden_value=true so the value is never returned by GET /api/v3.1/secrets/<key>"
    )
    assert captured["body"]["visibility"] == "tenant"
    assert captured["body"]["value"] == "test-value"


def test_upsert_secret_raises_on_non_2xx() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="backend on fire")

    transport = _mk_transport(handler)
    factory = _patch_factory(transport)

    with patch("dap.auth.token.httpx.Client", factory), patch("dap.orch_client.httpx.Client", factory):
        with pytest.raises(DapError, match="upsert secret"):
            upsert_secret(CFG, "k", "v", admin=ADMIN)


def test_list_secrets_filters_to_metadata_only() -> None:
    """The CLI MUST NOT surface secret values, even if the
    orchestrator stops respecting is_hidden_value.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "key": "dap_bmc_password",
                        "value": "SHOULD-NEVER-LEAK",
                        "is_hidden_value": True,
                        "visibility": "tenant",
                    },
                    {"key": "tls_ca", "is_hidden_value": False, "visibility": "tenant"},
                ]
            },
        )

    transport = _mk_transport(handler)
    factory = _patch_factory(transport)

    with patch("dap.auth.token.httpx.Client", factory), patch("dap.orch_client.httpx.Client", factory):
        rows = list_secrets(CFG, admin=ADMIN)
    # The returned rows have NO `value` key.
    for r in rows:
        assert "value" not in r, f"list_secrets MUST drop the `value` field; got {r}"
    assert rows[0]["key"] == "dap_bmc_password"
    assert rows[0]["is_hidden_value"] is True


def test_get_secret_meta_returns_value_null_for_hidden() -> None:
    """Live verified: orchestrator returns value=null for hidden
    secrets even to admin clients.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "key": "dap_bmc_password",
                "is_hidden_value": True,
                "value": None,
                "visibility": "tenant",
            },
        )

    transport = _mk_transport(handler)
    factory = _patch_factory(transport)

    with patch("dap.auth.token.httpx.Client", factory), patch("dap.orch_client.httpx.Client", factory):
        meta = get_secret_meta(CFG, "dap_bmc_password", admin=ADMIN)
    assert meta["value"] is None
    assert meta["is_hidden_value"] is True


def test_delete_secret_swallows_404() -> None:
    """Calling delete on a missing key MUST be a no-op."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    transport = _mk_transport(handler)
    factory = _patch_factory(transport)

    with patch("dap.auth.token.httpx.Client", factory), patch("dap.orch_client.httpx.Client", factory):
        delete_secret(CFG, "missing", admin=ADMIN)  # no exception


def test_get_secret_meta_404_raises_with_actionable_message() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    transport = _mk_transport(handler)
    factory = _patch_factory(transport)

    with patch("dap.auth.token.httpx.Client", factory), patch("dap.orch_client.httpx.Client", factory):
        with pytest.raises(DapError, match="does not exist"):
            get_secret_meta(CFG, "missing", admin=ADMIN)
