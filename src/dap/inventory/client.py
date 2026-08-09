"""Read / write operations against ``/api/v2/endpoints`` on the orchestrator.

Two auth modes are supported, chosen by what the operator has set up:

- **Session cookies** (primary). After ``dap auth login`` the portal
  session is persisted to disk; the inventory functions attach those
  cookies to the httpx client and the orchestrator's nginx auth filter
  accepts the request.
- **Bearer token** (advanced fallback). Available when an admin client
  has been provisioned via ``dap auth bootstrap-service-account``;
  ``mint_onprem_token`` is used to mint a token for each call. Useful
  on installs where the OIDC callback path is broken upstream (see
  ``docs/chart-bugs.md``).

Idempotency:

- POST is used the first time a BMC IP is seen. PATCH on subsequent
  runs, matched by ``address`` substring, so re-running
  ``dap inventory onboard-bmc`` against a partial set never duplicates.
- The orchestrator-side Redfish probe still runs inside the
  orchestrator. A pre-flight probe from the operator's machine is out
  of scope for this module.
"""

from __future__ import annotations

from typing import Any

import httpx

from ..auth import mint_onprem_token
from ..auth.session import Session
from ..bootstrap import BootstrapResult
from ..config import ClusterConfig
from ..errors import DapError
from .models import BmcEndpoint


def _attach_auth(
    cx: httpx.Client,
    config: ClusterConfig,
    *,
    bearer: str | None,
    session: Session | None,
    admin: BootstrapResult | None,
) -> dict[str, str]:
    """Wire an auth credential into *cx*. Return headers to add.

    Preference order: a portal-minted raw bearer (what the orchestrator's
    ``/api/v2/endpoints`` filter actually accepts -- note: raw token, NOT the
    ``Bearer`` scheme), then a persisted login session cookie, then an
    onprem-minted admin token.
    """
    if bearer:
        return {"Authorization": bearer}
    if session is not None:
        session.attach(cx)
        return {}
    if admin is not None:
        tok = mint_onprem_token(
            config,
            client_id=admin.client_id,
            client_secret=admin.client_secret,
        )
        return {"Authorization": f"Bearer {tok.raw}"}
    raise DapError(
        "no auth available. Run `dap auth login` (primary) or `dap auth bootstrap-service-account` (advanced)."
    )


def list_endpoints(
    config: ClusterConfig,
    *,
    bearer: str | None = None,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """GET ``/api/v2/endpoints`` and return the parsed result list."""
    with httpx.Client(verify=not insecure, timeout=10.0, follow_redirects=False) as cx:
        headers = _attach_auth(cx, config, bearer=bearer, session=session, admin=admin)
        r = cx.get(
            f"{config.orchestrator_url}/api/v2/endpoints?limit={limit}",
            headers=headers,
        )
    if r.status_code == 401:
        raise DapError("401 from /api/v2/endpoints. The portal session has likely expired; run `dap auth login` again.")
    if r.status_code != 200:
        raise DapError(f"list endpoints failed: HTTP {r.status_code} {r.text[:300]}")
    return r.json().get("results", [])


def onboard_bmc(
    config: ClusterConfig,
    bmc: BmcEndpoint,
    *,
    bearer: str | None = None,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
    existing: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Onboard *bmc* (POST new / PATCH existing). Returns the API row."""
    if existing is None:
        existing = list_endpoints(config, bearer=bearer, session=session, admin=admin, insecure=insecure)

    match_id = None
    for row in existing:
        if bmc.ip in (row.get("address") or row.get("bmcAddress") or ""):
            match_id = row.get("id") or row.get("uuid")
            break

    payload = {
        "name": bmc.hostname,
        "protocol": "Redfish",
        "address": f"https://{bmc.ip}",
        "credentials": {"username": bmc.username, "password": bmc.password},
        "vendor": bmc.vendor,
        **({"model": bmc.model} if bmc.model else {}),
        **({"serialNumber": bmc.serial_number} if bmc.serial_number else {}),
        "tags": list(bmc.tags),
    }

    with httpx.Client(verify=not insecure, timeout=30.0, follow_redirects=False) as cx:
        headers = _attach_auth(cx, config, bearer=bearer, session=session, admin=admin)
        if match_id:
            r = cx.patch(
                f"{config.orchestrator_url}/api/v2/endpoints/{match_id}",
                headers=headers,
                json=payload,
            )
        else:
            r = cx.post(
                f"{config.orchestrator_url}/api/v2/endpoints",
                headers=headers,
                json=payload,
            )
    if r.status_code == 401:
        raise DapError("401 from /api/v2/endpoints. The portal session has likely expired; run `dap auth login` again.")
    if r.status_code not in (200, 201):
        action = "PATCH" if match_id else "POST"
        raise DapError(f"{action} {bmc.hostname} failed: HTTP {r.status_code} {r.text[:400]}")
    return r.json() if r.text else {"id": match_id or "(unknown)"}
