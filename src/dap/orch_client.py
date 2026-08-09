"""Orchestrator REST client setup.

Single source of truth for the auth contract on the orchestrator's
``/api/v3.1/*`` surface (blueprints, deployments, executions,
secrets). Two things make this surface different from the
``/api/v2/*`` endpoints that ``inventory/client.py`` talks to:

1. **Authorization vs Cookie.** The orchestrator's session-svc
   base64-decodes the raw ``Authorization`` header value and trips
   at the space inside ``Bearer ``. Every v3.1 request MUST carry
   ``Cookie: session.id=<jwt>`` instead. ``attach_to_orchestrator``
   below does this regardless of whether the caller arrived via a
   browser session (which already has a portal-issued ``session.id``
   in the cookie jar) or via a service-account client_credentials
   mint (which has to inject the freshly minted Bearer into the
   cookie jar under the same name).

2. **Long timeouts.** The first install of a blueprint inside a
   fresh deployment provisions an ansible-core venv + galaxy
   collections inside the orchestrator's mgmtworker pod. On a cold
   pod this takes 8-15 minutes end-to-end. The default httpx
   ``timeout=10`` cannot cope. Default here is 60s per call, with
   the blueprint client polling on top.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from contextlib import contextmanager

import httpx

from .auth import mint_onprem_token
from .auth.session import Session
from .bootstrap import BootstrapResult
from .config import ClusterConfig
from .errors import DapError


def attach_to_orchestrator(
    cx: httpx.Client,
    config: ClusterConfig,
    *,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
) -> None:
    """Wire orchestrator auth onto *cx*.

    Resolution order:

    1. **Browser session** (preferred). ``session.attach(cx)`` populates
       the cookie jar with the portal's ``session.id`` cookie. The
       orchestrator accepts that cookie verbatim for v3.1 calls.
    2. **Service account** (``dap auth bootstrap-service-account`` or
       ``dap auth import-client-credentials``). Mints a Bearer JWT
       via ``/api/v1/oidc/token`` and writes it into the cookie jar
       as ``session.id=<jwt>``. The ``Authorization`` header is NOT
       set -- see module docstring.
    """
    if session is not None:
        session.attach(cx)
        portal_session_id = next(
            (c["value"] for c in session.cookies if c["name"] == "session.id"),
            None,
        )
        if not portal_session_id:
            raise DapError("persisted session is missing the `session.id` cookie. Re-run `dap auth login`.")
        # Portal-scoped session JWTs require an anti-CSRF header on
        # every state-changing call. The csrf token is a claim inside
        # the JWT itself; the orchestrator's session-svc compares the
        # `CSRF-Token` header against the claim and 401s at the nginx
        # layer if they do not match (or if the header is missing on
        # a PUT/POST/PATCH/DELETE). Service-account Bearer tokens
        # (admin path below) are exempt because they have a different
        # scope claim and bypass the CSRF gate.
        csrf = _csrf_from_jwt(portal_session_id)
        if csrf:
            cx.headers["CSRF-Token"] = csrf
        return
    if admin is not None:
        token = mint_onprem_token(
            config,
            client_id=admin.client_id,
            client_secret=admin.client_secret,
        )
        cx.cookies.set(
            "session.id",
            token.raw,
            domain=_host(config.orchestrator_url),
            path="/",
        )
        return
    raise DapError(
        "no auth available. Run `dap auth login` (primary) or `dap auth import-client-credentials` (service account)."
    )


@contextmanager
def open_orchestrator_client(
    config: ClusterConfig,
    *,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
    timeout: float = 60.0,
) -> Iterator[httpx.Client]:
    """Context manager that yields an authenticated httpx.Client
    targeting the orchestrator. Cleans up the underlying connection
    pool on exit.
    """
    # Honor a configured private-CA bundle so TLS is verified against it
    # even on the default insecure path. Only when no bundle is configured
    # does verification fall back to the appliance's insecure default.
    verify: bool | str = config.ca_bundle or (not insecure)
    with httpx.Client(
        base_url=config.orchestrator_url,
        verify=verify,
        timeout=timeout,
        headers={"Accept": "application/json"},
    ) as cx:
        attach_to_orchestrator(cx, config, session=session, admin=admin)
        yield cx


def _host(url: str) -> str:
    """Pull the host portion out of a URL for cookie scoping."""
    after_scheme = url.split("://", 1)[-1]
    return after_scheme.split("/", 1)[0]


def _csrf_from_jwt(token: str) -> str | None:
    """Best-effort decode of the ``csrf`` claim from a session JWT.

    Returns ``None`` if the token does not look like a JWT or the
    payload cannot be decoded. The orchestrator session-svc puts the
    expected ``CSRF-Token`` value into the JWT's ``csrf`` claim; the
    caller mirrors it back in a header to pass the anti-CSRF gate.
    """
    if token.count(".") < 2:
        return None
    payload_b64 = token.split(".", 2)[1]
    payload_b64 += "=" * (-len(payload_b64) % 4)
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload_b64))
    except ValueError, json.JSONDecodeError:
        return None
    csrf = claims.get("csrf")
    return csrf if isinstance(csrf, str) else None
