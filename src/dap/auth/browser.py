"""Browser-style OIDC code-flow login.

Walks the same redirect chain a real browser would: hit the Keycloak
``/auth`` endpoint, fill the login form, follow the 302 back to the
portal's ``/api/v2/auth/callback``, and let the portal set its
session cookie.

The ``state`` parameter passed to Keycloak is opaque from Keycloak's
side, but the portal's callback handler decodes it as base64 to
determine where to redirect after login. Sending a non-base64 state
causes the callback to return a 4xx, which the portal nginx then
maps to a redirect to dell.com -- not an OIDC failure, a state-
encoding failure. ``state`` therefore MUST be the URL-encoding of a
base64 string (``L2hvbWU%3D`` for the standard ``"/home"`` landing).
"""

from __future__ import annotations

import base64
import re
import urllib.parse
from dataclasses import dataclass

import httpx

from ..config import ClusterConfig
from ..errors import DapError


@dataclass
class BrowserLoginState:
    """Mutable state held across the OIDC code-flow redirect chain."""

    cookies: httpx.Cookies
    cluster: ClusterConfig


def _state_for(landing_path: str = "/home") -> str:
    """Encode *landing_path* the way the portal callback expects.

    The callback decodes ``state`` as base64 then treats the result as
    the post-login redirect target. Sending raw URL-encoded
    ``%2Fhome`` causes the callback to mis-decode and return a 4xx,
    which the portal's nginx maps to a redirect to dell.com.
    """
    b64 = base64.b64encode(landing_path.encode()).decode().rstrip("=")
    return urllib.parse.quote(b64 + "=" if landing_path else b64)


def browser_login(
    config: ClusterConfig,
    username: str,
    password: str,
    *,
    insecure: bool = True,
    timeout: float = 15.0,
    max_attempts: int = 5,
) -> BrowserLoginState:
    """Walk the OIDC authorisation code flow and return a portal session.

    Retries up to ``max_attempts`` times because DAP 2.0.0.1's
    Keycloak callback intermittently bounces stale ``session_code``
    requests to a dell.com marketing page (chart-bug #1). Each retry
    opens a fresh httpx client + a fresh Keycloak ``session_code``.
    A user-supplied wrong password fails fast on the first attempt
    because ``_extract_keycloak_error`` returns "Invalid username or
    password", which the retry loop treats as terminal.
    """
    last_err: DapError | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return _browser_login_once(config, username, password, insecure=insecure, timeout=timeout)
        except DapError as e:
            last_err = e
            msg = str(e).lower()
            # Terminal failures: do not retry on bad credentials,
            # realm-not-found, or password reset prompts.
            if any(token in msg for token in ("invalid username", "invalid password", "realm changed", "account is")):
                raise
            if attempt == max_attempts:
                raise
    # Defensive: loop always either returns or raises above.
    raise last_err or DapError("portal login retry loop exited without result")


def _browser_login_once(
    config: ClusterConfig,
    username: str,
    password: str,
    *,
    insecure: bool,
    timeout: float,
) -> BrowserLoginState:
    """Single OIDC walk; called by :func:`browser_login` once per attempt."""
    state_b = _state_for("/home")
    auth_url = (
        f"{config.keycloak_auth_url}"
        f"?client_id=auth-client&redirect_uri={config.portal_url}/api/v2/auth/callback"
        f"&response_type=code&scope=openid+profile&state={state_b}"
    )
    verify: bool | str = (config.ca_bundle or True) if not insecure else False
    with httpx.Client(verify=verify, timeout=timeout, http2=False, follow_redirects=True) as cx:
        r = cx.get(auth_url)
        m = re.search(rb'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"', r.content)
        if not m:
            raise DapError("could not find Keycloak login form on portal; has the realm changed?")
        action = m.group(1).decode().replace("&amp;", "&")
        if action.startswith("/"):
            action = config.portal_url + action

        r = cx.post(
            action,
            data={"username": username, "password": password, "credentialId": ""},
        )
        if "/home" not in str(r.url) and "/portal" not in str(r.url):
            err = _extract_keycloak_error(r.content)
            host = getattr(r.url, "host", "<unknown>")
            # Chart-bug #1: portal callback bounces to dell.com on
            # stale session_code. Surface that specifically so the
            # operator knows a retry is the fix.
            if host.endswith("dell.com"):
                raise DapError(
                    "portal login bounced to dell.com (DAP 2.0.0.1 "
                    "chart-bug #1, stale Keycloak session_code). The "
                    "CLI retries up to 5 times; please re-run the "
                    "command if all retries hit this."
                )
            raise DapError(f"portal login failed at {r.url}: {err or '(no feedback)'}")

        return BrowserLoginState(cookies=cx.cookies, cluster=config)


def _follow_chain(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    data: dict[str, str] | None = None,
    max_hops: int = 12,
) -> httpx.Response:
    """Manual redirect-follow that converts 302-after-POST to GET.

    httpx ``follow_redirects=True`` handles this correctly, but doing
    it explicitly surfaces each intermediate hop in error messages
    and keeps the behaviour pinned across httpx releases.
    """
    body = data if method != "GET" else None
    for _ in range(max_hops):
        r = client.request(method, url, data=body)
        if r.status_code in (301, 302, 303, 307, 308):
            loc = r.headers.get("location")
            if not loc:
                return r
            url = (
                loc
                if loc.startswith("http")
                else (f"{urllib.parse.urlsplit(url).scheme}://{urllib.parse.urlsplit(url).netloc}{loc}")
            )
            method, body = "GET", None
            continue
        return r
    raise DapError("too many redirects during portal login")


def _extract_keycloak_error(body: bytes) -> str | None:
    m = re.search(rb'kc-feedback-text"[^>]*>([^<]+)', body)
    return m.group(1).decode(errors="replace").strip() if m else None
