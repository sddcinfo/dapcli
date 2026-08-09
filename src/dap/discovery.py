"""Auto-discover cluster metadata from a portal URL.

Saves the operator from having to know the Keycloak realm UUID. Every
unauthenticated request to the portal's API endpoints comes back with
a ``401`` plus an ``X-Login-URL`` header whose path embeds the realm
UUID. Parsing that one header is enough to bootstrap a config from
just the portal hostname.
"""

from __future__ import annotations

import re
import urllib.parse

import httpx

from .errors import DapError

REALM_PATH_PATTERN = re.compile(r"/auth/realms/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/")


def discover_realm(portal_url: str, *, insecure: bool = True, timeout: float = 10.0) -> str:
    """Return the customer realm UUID exposed by *portal_url*.

    Hits an API path on the portal that responds with ``401`` for
    unauthenticated clients and includes an ``X-Login-URL`` header
    pointing at the Keycloak auth endpoint. The realm UUID lives in
    that path. The portal does not need any credentials for this
    probe; the realm UUID is public information.

    Raises:
        DapError: if the portal does not return the expected header
            (likely because *portal_url* is not a DAP portal).
    """
    url = portal_url.rstrip("/") + "/api/v2/endpoints"
    with httpx.Client(verify=not insecure, timeout=timeout, follow_redirects=False) as cx:
        r = cx.get(url)
    header = r.headers.get("x-login-url") or r.headers.get("X-Login-URL")
    if not header:
        raise DapError(
            f"{portal_url} did not return an X-Login-URL header on /api/v2/endpoints. "
            f"Is this a DAP portal? Got HTTP {r.status_code}."
        )
    # The header value may be a relative path or a full URL; parse either.
    candidate_path = header if header.startswith("/") else urllib.parse.urlsplit(header).path
    m = REALM_PATH_PATTERN.search(candidate_path)
    if not m:
        raise DapError(f"X-Login-URL header did not contain a /auth/realms/<uuid>/ path: {header!r}")
    return m.group(1)


def derive_orchestrator_url(portal_url: str) -> str:
    """Default orchestrator URL: substitute 'dap-portal' -> 'dap-orchestrator'.

    Matches the convention DAP installs use. Override via
    ``dap config init --orchestrator <url>`` for non-standard layouts.
    """
    return portal_url.rstrip("/").replace("dap-portal", "dap-orchestrator")
