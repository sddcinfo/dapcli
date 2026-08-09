"""Token acquisition for the generic ``/rest/v1`` command layer.

DAP authenticates ``/rest/v1`` calls with a raw bearer token in the
``Authorization`` header (not ``Authorization: Bearer ...`` -- just the token).
Tokens are obtained one of two ways:

- a persisted raw token (``dap config set-credentials --token`` /
  ``dap tokens api-token --save``);
- an OAuth2 ``client_credentials`` exchange at
  ``{portal_server}/rest/v1/oidc/token``. The portal is the OIDC issuer; the
  orchestrator accepts portal-issued tokens for its own API even though its
  own token endpoint rejects the client-credentials grant.

The bearer is then reused for every request until it 401s, at which point the
caller re-mints.
"""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass
from typing import Any

import httpx

from ..errors import DapError
from .config import Binding, Config, resolve_binding
from .credentials import CredentialStore


def decode_claims(token: str) -> dict[str, Any]:
    """Best-effort decode of a JWT payload (no signature verification)."""
    if token.count(".") < 2:
        return {}
    payload = token.split(".", 2)[1]
    payload += "=" * (-len(payload) % 4)
    try:
        return json.loads(base64.urlsafe_b64decode(payload))
    except ValueError, json.JSONDecodeError:
        return {}


def is_expired(token: str, *, skew: int = 60) -> bool:
    """True if *token*'s ``exp`` claim is in the past (within *skew* seconds).

    A token whose payload can't be decoded or carries no numeric ``exp`` is
    treated as live -- the server stays the authority and 401s if wrong,
    rather than discarding an unparseable token.
    """
    exp = decode_claims(token).get("exp")
    if not isinstance(exp, (int, float)):
        return False
    return time.time() >= exp - skew


@dataclass(frozen=True)
class MintedToken:
    raw: str
    expires_in: int
    claims: dict[str, Any]


def mint_token(
    server: str,
    *,
    client_id: str,
    client_secret: str,
    tenant_id: str | None,
    grant_type: str = "client_credentials",
    insecure: bool = False,
    timeout: float = 15.0,
) -> MintedToken:
    """Exchange client credentials for a bearer token at ``/rest/v1/oidc/token``."""
    # the OIDC token endpoint validates the org UUID under the `org_id` key
    # (the reference CLI's `--tenant-id` flag is just its surface name for it)
    body = {"grant_type": grant_type, "client_id": client_id, "client_secret": client_secret}
    if tenant_id:
        body["org_id"] = tenant_id
    url = f"{server.rstrip('/')}/rest/v1/oidc/token"
    with httpx.Client(verify=not insecure, timeout=timeout) as cx:
        r = cx.post(url, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
    if r.status_code != 200:
        raise DapError(f"token request failed: HTTP {r.status_code} {r.text[:400]}")
    try:
        data = r.json()
    except json.JSONDecodeError:
        # some deployments return the bare token
        raw = r.text.strip()
        return MintedToken(raw=raw, expires_in=0, claims=decode_claims(raw))
    raw = data.get("access_token") or data.get("token")
    if not raw:
        raise DapError(f"token response missing access_token: {data}")
    return MintedToken(raw=raw, expires_in=int(data.get("expires_in", 0)), claims=decode_claims(raw))


class TokenProvider:
    """Resolve (and cache) the bearer a binding should present."""

    def __init__(self, config: Config, store: CredentialStore | None = None) -> None:
        self.config = config
        self.store = store or CredentialStore()

    def bearer(self, binding: Binding) -> str:
        secret = self.store.get(binding.user.name)
        can_mint = bool(binding.user.client_id and secret.client_secret)
        # Reuse a persisted token only while it is still live. A stale token is
        # silently re-minted whenever client credentials are on hand, so the
        # operator never has to `dap tokens api-token --save` by hand on expiry.
        if secret.token and not (can_mint and is_expired(secret.token)):
            return secret.token
        if can_mint:
            # mint against the portal cluster of the active context (the issuer)
            portal = resolve_binding(self.config, "portal")
            minted = mint_token(
                portal.cluster.server,
                client_id=binding.user.client_id,
                client_secret=secret.client_secret,
                tenant_id=binding.user.tenant_id,
                grant_type=binding.user.grant_type,
                insecure=portal.cluster.insecure_skip_tls_verify,
            )
            self.store.set(binding.user.name, token=minted.raw)
            return minted.raw
        if secret.token:
            return secret.token
        raise DapError(
            f"no token for user {binding.user.name!r}. Save one with "
            f"`dap tokens api-token --save` or `dap config set-credentials {binding.user.name} --token <t>`."
        )

    def invalidate(self, binding: Binding) -> None:
        """Drop a cached token (e.g. after a 401) so the next call re-mints."""
        if self.store.get(binding.user.name).client_secret:
            self.store.clear(binding.user.name, key="token")
