"""Token layer: client-credentials mint, stored-token reuse, claim decode."""

import base64
import json
import time
from unittest.mock import patch

import httpx
import pytest

from dap.errors import DapError
from dap.rest.auth import TokenProvider, decode_claims, is_expired, mint_token
from dap.rest.config import Cluster, Config, Context, User, resolve_binding
from dap.rest.credentials import CredentialStore

# header.{"roles":["Portal Administrator"]}.sig
_JWT = "eyJhbGciOiJub25lIn0.eyJyb2xlcyI6WyJQb3J0YWwgQWRtaW5pc3RyYXRvciJdfQ.sig"


def _jwt_exp(exp: int) -> str:
    """Build an unsigned JWT carrying a single ``exp`` claim."""
    payload = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).rstrip(b"=").decode()
    return f"eyJhbGciOiJub25lIn0.{payload}.sig"


def _factory(transport):
    orig = httpx.Client

    def make(**kw):
        kw.pop("transport", None)
        return orig(transport=transport, **kw)

    return make


def _config(tmp_path) -> Config:
    cfg = Config()
    cfg.upsert_cluster(Cluster(name="portal", server="https://dap-portal.example.com", insecure_skip_tls_verify=True))
    cfg.upsert_user(User(name="admin", client_id="00000000-0000-0000-0000-000000000010", tenant_id="t1"))
    cfg.upsert_context(Context(name="c", portal_cluster="portal", portal_user="admin"))
    cfg.current_context = "c"
    return cfg


def test_decode_claims_reads_roles():
    assert decode_claims(_JWT)["roles"] == ["Portal Administrator"]
    assert decode_claims("not-a-jwt") == {}


def test_mint_token_posts_client_credentials():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = request.content.decode()
        return httpx.Response(200, json={"access_token": _JWT, "expires_in": 1800})

    with patch("dap.rest.auth.httpx.Client", _factory(httpx.MockTransport(handler))):
        tok = mint_token(
            "https://dap-portal.example.com",
            client_id="00000000-0000-0000-0000-000000000010",
            client_secret="plaintext-test-value",
            tenant_id="t1",
        )
    assert tok.raw == _JWT
    assert seen["url"].endswith("/rest/v1/oidc/token")
    assert "grant_type=client_credentials" in seen["body"]
    assert "org_id=t1" in seen["body"]


def test_provider_prefers_stored_token(tmp_path):
    cfg = _config(tmp_path)
    store = CredentialStore(tmp_path / "credentials.json")
    store.set("admin", token="stored-raw-token")
    provider = TokenProvider(cfg, store)
    # no HTTP needed: stored token wins (socket block would fail a mint)
    assert provider.bearer(resolve_binding(cfg, "portal")) == "stored-raw-token"


def test_provider_mints_and_caches_when_only_secret(tmp_path):
    cfg = _config(tmp_path)
    store = CredentialStore(tmp_path / "credentials.json")
    store.set("admin", client_secret="plaintext-test-value")
    provider = TokenProvider(cfg, store)

    def handler(request):
        return httpx.Response(200, json={"access_token": _JWT, "expires_in": 1800})

    with patch("dap.rest.auth.httpx.Client", _factory(httpx.MockTransport(handler))):
        bearer = provider.bearer(resolve_binding(cfg, "portal"))
    assert bearer == _JWT
    assert store.get("admin").token == _JWT  # cached


def test_is_expired_handles_past_future_and_undecodable():
    assert is_expired(_jwt_exp(int(time.time()) - 3600)) is True
    assert is_expired(_jwt_exp(int(time.time()) + 3600)) is False
    # no exp claim / undecodable -> treated as live, server stays authority
    assert is_expired(_JWT) is False
    assert is_expired("not-a-jwt") is False


def test_provider_remints_when_stored_token_expired(tmp_path):
    cfg = _config(tmp_path)
    store = CredentialStore(tmp_path / "credentials.json")
    store.set("admin", token=_jwt_exp(int(time.time()) - 60), client_secret="plaintext-test-value")
    provider = TokenProvider(cfg, store)

    def handler(request):
        return httpx.Response(200, json={"access_token": _JWT, "expires_in": 1800})

    with patch("dap.rest.auth.httpx.Client", _factory(httpx.MockTransport(handler))):
        bearer = provider.bearer(resolve_binding(cfg, "portal"))
    assert bearer == _JWT  # stale token was re-minted, not returned
    assert store.get("admin").token == _JWT  # fresh token persisted


def test_provider_keeps_unexpired_stored_token_even_with_secret(tmp_path):
    cfg = _config(tmp_path)
    store = CredentialStore(tmp_path / "credentials.json")
    live = _jwt_exp(int(time.time()) + 3600)
    store.set("admin", token=live, client_secret="plaintext-test-value")
    provider = TokenProvider(cfg, store)
    # a live token short-circuits before any mint (socket block would fail one)
    assert provider.bearer(resolve_binding(cfg, "portal")) == live


def test_provider_errors_with_no_credentials(tmp_path):
    cfg = _config(tmp_path)
    store = CredentialStore(tmp_path / "credentials.json")
    provider = TokenProvider(cfg, store)
    with pytest.raises(DapError, match="no token for user"):
        provider.bearer(resolve_binding(cfg, "portal"))
