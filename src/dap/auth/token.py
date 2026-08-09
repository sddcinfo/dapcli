"""On-prem OIDC token mint.

DAP exposes two parallel token universes that both live behind
``https://dap-portal.<domain>`` and both look like OIDC:

- **Keycloak realm tokens** at
  ``/auth/realms/<realm>/protocol/openid-connect/token``. The browser
  SPA receives these after a successful user login. Issuer is
  ``.../auth/realms/<realm>``.
- **On-prem token-svc tokens** at ``/api/v1/oidc/token``. Every
  internal service uses these. Issuer is just
  ``https://dap-portal.<domain>`` (no ``/auth/realms`` suffix). The
  orchestrator's hzp-iam-proxy only accepts THESE tokens for the
  customer-facing REST APIs.

For headless automation the bootstrap helper provisions an admin
client registered in ``iam_mgmt_svc.clients``; subsequent calls go
through :func:`mint_onprem_token` to exchange that client's
credentials for a short-lived bearer token.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from typing import Any

import httpx

from ..config import ClusterConfig
from ..errors import DapError


@dataclass(frozen=True)
class AccessToken:
    """A minted OIDC access token plus its decoded claims."""

    raw: str
    expires_in: int
    token_type: str
    claims: dict[str, Any]


def mint_onprem_token(
    config: ClusterConfig,
    *,
    client_id: str,
    client_secret: str,
    insecure: bool = True,
    timeout: float = 10.0,
) -> AccessToken:
    """Mint a token from the on-prem ``/api/v1/oidc/token`` endpoint.

    The on-prem token-svc enforces three things over standard OIDC:

    - ``grant_type`` MUST be ``client_credentials``. No other grant
      type is accepted by this service.
    - ``org_id`` MUST be in the form body even though it would
      normally be implied by the client's registration.
    - Content type is ``application/x-www-form-urlencoded``.

    Args:
        config: Cluster to talk to.
        client_id: UUID of an ``iam_mgmt_svc.clients`` row with the
            right role bindings.
        client_secret: Plaintext secret (the value the client was
            registered with, NOT the salted hash from the DB).

    Raises:
        DapError: on non-200, with the server's error message inlined.
    """
    body = {
        "grant_type": "client_credentials",
        "client_id": client_id,
        "client_secret": client_secret,
        "org_id": config.org_id,
    }
    with httpx.Client(verify=not insecure, timeout=timeout) as cx:
        r = cx.post(
            config.onprem_token_url,
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
    if r.status_code != 200:
        raise DapError(f"on-prem token request failed: HTTP {r.status_code} {r.text[:400]}")
    data = r.json()
    tok = data.get("access_token")
    if not tok:
        raise DapError(f"on-prem token response missing access_token: {data}")
    return AccessToken(
        raw=tok,
        expires_in=int(data.get("expires_in", 0)),
        token_type=data.get("token_type", "Bearer"),
        claims=_decode_jwt_claims(tok),
    )


def _decode_jwt_claims(token: str) -> dict[str, Any]:
    """Best-effort decode of a JWT payload (no signature verification).

    Only used to surface ``roles`` to the operator after a successful
    token mint. Never relied upon for authorisation decisions.
    """
    if token.count(".") < 2:
        return {}
    payload_b64 = token.split(".", 2)[1]
    payload_b64 += "=" * (-len(payload_b64) % 4)
    try:
        return json.loads(base64.urlsafe_b64decode(payload_b64))
    except ValueError, json.JSONDecodeError:
        return {}
