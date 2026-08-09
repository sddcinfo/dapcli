"""Functional tests for :func:`dap.auth.browser.browser_login`.

The login chain is GET keycloak auth URL -> parse form action ->
POST credentials -> follow 302s -> land on portal /home. Each step
is intercepted with an httpx.MockTransport that returns canned bodies
and Location headers. No network is touched.
"""

from __future__ import annotations

from unittest.mock import patch

import httpx
import pytest

from dap.auth.browser import browser_login
from dap.config import ClusterConfig
from dap.errors import DapError

CFG = ClusterConfig(
    name="ut",
    portal_url="https://dap-portal.example.com",
    orchestrator_url="https://dap-orchestrator.example.com",
    realm="00000000-0000-0000-0000-000000000001",
    org_id="00000000-0000-0000-0000-000000000001",
)


_LOGIN_FORM_HTML = (
    b"<html><body>"
    b'<form id="kc-form-login" action="/auth/realms/REALM/login-actions/authenticate?session_code=x">'
    b'<input name="username"><input name="password" type="password">'
    b"</form></body></html>"
)

_FAILED_LOGIN_HTML = (
    b"<html><body>"
    b'<form id="kc-form-login" action="/auth/realms/REALM/login-actions/authenticate?session_code=x"></form>'
    b'<span class="kc-feedback-text">Invalid username or password</span>'
    b"</body></html>"
)


def _patched_httpx_client(transport: httpx.MockTransport):
    _OrigClient = httpx.Client

    def factory(**kw):
        kw.pop("transport", None)
        return _OrigClient(transport=transport, **kw)

    return patch("dap.auth.browser.httpx.Client", factory)


def test_browser_login_walks_oidc_chain_to_home() -> None:
    """Happy path: form fetched, creds POSTed, 302 chain lands on /home."""
    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, str(request.url)))
        url = str(request.url)
        if "/protocol/openid-connect/auth" in url:
            return httpx.Response(200, content=_LOGIN_FORM_HTML)
        if "/login-actions/authenticate" in url:
            # Keycloak 302s back to the portal callback with a code.
            return httpx.Response(
                302,
                headers={
                    "location": "https://dap-portal.example.com/api/v2/auth/callback?code=abc&state=L2hvbWU",
                },
            )
        if "/api/v2/auth/callback" in url:
            # Portal 302s to /home after exchanging the code.
            return httpx.Response(302, headers={"location": "/home"})
        if url.endswith("/home"):
            return httpx.Response(200, content=b"home page")
        return httpx.Response(404)

    with _patched_httpx_client(httpx.MockTransport(handler)):
        state = browser_login(CFG, "admin", "pwd")
    assert state.cluster is CFG
    # First request was the auth URL; the chain followed all the way to /home.
    assert any("openid-connect/auth" in u for _, u in seen)
    assert any("/api/v2/auth/callback" in u for _, u in seen)
    assert any(u.endswith("/home") for _, u in seen)


def test_browser_login_raises_when_form_not_found() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>no login form here</html>")

    with _patched_httpx_client(httpx.MockTransport(handler)):
        with pytest.raises(DapError, match="could not find Keycloak login form"):
            browser_login(CFG, "admin", "pwd")


def test_browser_login_surfaces_keycloak_error_feedback() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/protocol/openid-connect/auth" in url:
            return httpx.Response(200, content=_LOGIN_FORM_HTML)
        # Keycloak responds to bad creds by re-serving the login form
        # with an error message embedded -- no redirect to /home.
        return httpx.Response(200, content=_FAILED_LOGIN_HTML)

    with _patched_httpx_client(httpx.MockTransport(handler)):
        with pytest.raises(DapError, match="Invalid username or password"):
            browser_login(CFG, "admin", "wrong-pwd")
