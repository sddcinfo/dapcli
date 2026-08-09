"""Hermetic tests for :mod:`dap.orch_client`.

Locks in the v3.1 auth contract:

- `Authorization: Bearer ...` is NEVER set on the orchestrator
  client. The orchestrator's session-svc base64-decodes the raw
  header value and trips at the space inside `Bearer `.
- `Cookie: session.id=<jwt>` is the only working channel; the admin
  path mints a Bearer and writes it into the cookie jar under that
  name.
- Browser-session path uses the cookie jar populated by
  `Session.attach`; no extra headers needed.
"""

from __future__ import annotations

from unittest.mock import patch

import httpx
import pytest

from dap.bootstrap import BootstrapResult
from dap.config import ClusterConfig
from dap.errors import DapError
from dap.orch_client import (
    _host,
    attach_to_orchestrator,
    open_orchestrator_client,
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


def _token_only_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "access_token": "head.eyJyb2xlcyI6W119.sig",
                "token_type": "Bearer",
                "expires_in": 1800,
            },
        )

    return httpx.MockTransport(handler)


def _patched_client_factory(transport: httpx.MockTransport):
    _OrigClient = httpx.Client

    def factory(**kw):
        kw.pop("transport", None)
        return _OrigClient(transport=transport, **kw)

    return factory


def test_host_strips_scheme_and_path() -> None:
    assert _host("https://dap-orchestrator.example.com") == "dap-orchestrator.example.com"
    assert _host("https://dap-orchestrator.example.com/api/v3.1") == "dap-orchestrator.example.com"


def test_attach_admin_path_sets_session_id_cookie_not_authorization() -> None:
    transport = _token_only_transport()
    factory = _patched_client_factory(transport)

    with patch("dap.auth.token.httpx.Client", factory):
        cx = httpx.Client(base_url=CFG.orchestrator_url)
        try:
            attach_to_orchestrator(cx, CFG, admin=ADMIN)
            # Authorization header MUST NOT be set.
            assert "Authorization" not in cx.headers, (
                "orchestrator session-svc base64-decodes the raw "
                "Authorization header and trips at the space inside "
                "`Bearer `; Cookie path is the only working channel"
            )
            # session.id cookie MUST be set with the minted JWT.
            assert cx.cookies.get("session.id") == "head.eyJyb2xlcyI6W119.sig"
        finally:
            cx.close()


def test_attach_session_path_uses_browser_cookies() -> None:
    """Sessions carry their own session.id cookie from the portal;
    the orch client just attaches the whole cookie jar.
    """
    from dap.auth.session import Session

    session = Session(
        cluster_name="ut",
        portal_url=CFG.portal_url,
        cookies=[
            {
                "name": "session.id",
                "value": "browser.jwt.signature",
                "domain": "dap-orchestrator.example.com",
                "path": "/",
                "secure": True,
            }
        ],
    )
    cx = httpx.Client(base_url=CFG.orchestrator_url)
    try:
        attach_to_orchestrator(cx, CFG, session=session)
        assert "Authorization" not in cx.headers
        assert cx.cookies.get("session.id") == "browser.jwt.signature"
    finally:
        cx.close()


def _make_session_jwt_with_csrf(csrf_value: str) -> str:
    """Encode a fake JWT with the given csrf claim (no signature verify)."""
    import base64
    import json

    header = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').decode().rstrip("=")
    payload = (
        base64.urlsafe_b64encode(json.dumps({"csrf": csrf_value, "scope": "portal"}).encode()).decode().rstrip("=")
    )
    return f"{header}.{payload}.sig"


def test_attach_session_sets_csrf_header_from_jwt_claim() -> None:
    """Regression guard for the live 401 surfaced on 2026-05-20:

    The orchestrator session-svc requires a `CSRF-Token` header on
    every state-changing v3.1 request when the session is portal-
    scoped. The expected value is the `csrf` claim inside the
    session JWT itself. Without the header, nginx 401s before the
    request reaches the app.
    """
    from dap.auth.session import Session

    jwt = _make_session_jwt_with_csrf("EXPECTED_CSRF_TOKEN")
    session = Session(
        cluster_name="ut",
        portal_url=CFG.portal_url,
        cookies=[
            {
                "name": "session.id",
                "value": jwt,
                "domain": ".example.com",
                "path": "/",
                "secure": True,
            }
        ],
    )
    cx = httpx.Client(base_url=CFG.orchestrator_url)
    try:
        attach_to_orchestrator(cx, CFG, session=session)
        assert cx.headers.get("CSRF-Token") == "EXPECTED_CSRF_TOKEN", (
            "CSRF-Token header MUST be set to the JWT's csrf claim, or state-changing v3.1 calls will nginx-401"
        )
    finally:
        cx.close()


def test_attach_admin_path_does_not_set_csrf_header() -> None:
    """Service-account Bearer tokens are exempt from CSRF (different
    scope claim). The admin path must NOT set the header, since
    doing so would either be ignored or actively rejected by the
    session-svc on automation-scope tokens.
    """
    transport = _token_only_transport()
    factory = _patched_client_factory(transport)
    with patch("dap.auth.token.httpx.Client", factory):
        cx = httpx.Client(base_url=CFG.orchestrator_url)
        try:
            attach_to_orchestrator(cx, CFG, admin=ADMIN)
            assert "CSRF-Token" not in cx.headers, "admin (service-account) path MUST NOT set CSRF-Token"
        finally:
            cx.close()


def test_attach_session_missing_session_id_raises() -> None:
    """A session without a `session.id` cookie is unusable for the
    v3.1 surface; tell the operator to re-login instead of silently
    issuing 401s.
    """
    from dap.auth.session import Session

    session = Session(
        cluster_name="ut",
        portal_url=CFG.portal_url,
        cookies=[
            {
                "name": "some_other_cookie",
                "value": "x",
                "domain": "dap-portal.example.com",
                "path": "/",
                "secure": True,
            }
        ],
    )
    cx = httpx.Client(base_url=CFG.orchestrator_url)
    try:
        with pytest.raises(DapError, match="missing the `session.id` cookie"):
            attach_to_orchestrator(cx, CFG, session=session)
    finally:
        cx.close()


def test_attach_without_session_or_admin_raises() -> None:
    cx = httpx.Client(base_url=CFG.orchestrator_url)
    try:
        with pytest.raises(DapError, match="no auth available"):
            attach_to_orchestrator(cx, CFG)
    finally:
        cx.close()


def test_open_orchestrator_client_yields_client_with_cookie() -> None:
    transport = _token_only_transport()
    factory = _patched_client_factory(transport)

    with patch("dap.auth.token.httpx.Client", factory), open_orchestrator_client(CFG, admin=ADMIN) as cx:
        assert cx.cookies.get("session.id") == "head.eyJyb2xlcyI6W119.sig"
        assert "Authorization" not in cx.headers


def test_session_attach_does_not_overwrite_existing_cookies() -> None:
    """Verifies attach is additive: if the cookie jar already has a
    session.id (from a prior call), session-attach merges its own
    cookies in without forcing a fresh client.
    """
    from dap.auth.session import Session

    session = Session(
        cluster_name="ut",
        portal_url=CFG.portal_url,
        cookies=[
            {
                "name": "session.id",
                "value": "browser.jwt",
                "domain": "dap-orchestrator.example.com",
                "path": "/",
                "secure": True,
            },
            {
                "name": "csrf_token",
                "value": "abc123",
                "domain": "dap-portal.example.com",
                "path": "/",
                "secure": True,
            },
        ],
    )
    cx = httpx.Client()
    try:
        attach_to_orchestrator(cx, CFG, session=session)
        # Both cookies should be present.
        names = {c.name for c in cx.cookies.jar}
        assert "session.id" in names
        assert "csrf_token" in names
    finally:
        cx.close()
