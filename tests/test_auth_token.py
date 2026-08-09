"""Hermetic tests for :mod:`dap.auth.token`.

The on-prem token request shape (form encoding, required ``org_id``,
grant type) is verified without hitting the network. Every httpx call
is intercepted with a MockTransport.
"""

from __future__ import annotations

import json
from unittest.mock import patch

import httpx
import pytest

from dap.auth.token import _decode_jwt_claims, mint_onprem_token
from dap.config import ClusterConfig
from dap.errors import DapError


def _stub_cluster() -> ClusterConfig:
    return ClusterConfig(
        name="ut",
        portal_url="https://dap-portal.example.com",
        orchestrator_url="https://dap-orchestrator.example.com",
        realm="00000000-0000-0000-0000-000000000001",
        org_id="00000000-0000-0000-0000-000000000001",
    )


def test_mint_onprem_token_sends_required_form_fields() -> None:
    cfg = _stub_cluster()
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["content_type"] = request.headers.get("content-type")
        captured["body"] = request.content.decode()
        return httpx.Response(
            200,
            json={"access_token": "header.eyJyb2xlcyI6WyJBZG1pbiJdfQ.sig", "token_type": "Bearer", "expires_in": 1800},
        )

    transport = httpx.MockTransport(handler)
    _OrigClient = httpx.Client

    def _client_factory(**kw):
        kw.pop("transport", None)
        return _OrigClient(transport=transport, **kw)

    with patch("dap.auth.token.httpx.Client", _client_factory):
        tok = mint_onprem_token(cfg, client_id="client-id", client_secret="secret")

    assert captured["url"].endswith("/api/v1/oidc/token")
    assert captured["content_type"].startswith("application/x-www-form-urlencoded")
    for needle in (
        "grant_type=client_credentials",
        "client_id=client-id",
        "client_secret=secret",
        f"org_id={cfg.org_id}",
    ):
        assert needle in captured["body"], f"missing form field: {needle}"
    assert tok.raw.startswith("header.")
    assert tok.claims == {"roles": ["Admin"]}


def test_mint_onprem_token_raises_on_400() -> None:
    cfg = _stub_cluster()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={"http_status_code": 400, "messages": [{"message": "invalid grant type"}]},
        )

    transport = httpx.MockTransport(handler)
    _OrigClient = httpx.Client

    def _client_factory(**kw):
        kw.pop("transport", None)
        return _OrigClient(transport=transport, **kw)

    with patch("dap.auth.token.httpx.Client", _client_factory), pytest.raises(DapError, match="HTTP 400"):
        mint_onprem_token(cfg, client_id="x", client_secret="y")


def test_decode_jwt_claims_handles_missing_padding() -> None:
    import base64

    payload = base64.urlsafe_b64encode(json.dumps({"a": 1}).encode()).decode().rstrip("=")
    token = f"hdr.{payload}.sig"
    assert _decode_jwt_claims(token) == {"a": 1}


def test_decode_jwt_claims_safe_on_garbage() -> None:
    assert _decode_jwt_claims("not.a.jwt") == {}
    assert _decode_jwt_claims("no-dots-here") == {}
