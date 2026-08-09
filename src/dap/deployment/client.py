"""Deployment-level HTTP calls (separate from blueprint-level CRUD).

A deployment is an instance of a blueprint with concrete inputs.
The orchestrator distinguishes deployment lifecycle (install /
uninstall workflows + the underlying record) from blueprint
lifecycle (yaml upload + parsing), so dap-cli matches that split.
"""

from __future__ import annotations

from typing import Any

from ..auth.session import Session
from ..bootstrap import BootstrapResult
from ..config import ClusterConfig
from ..errors import DapError
from ..orch_client import open_orchestrator_client


def list_deployments(
    config: ClusterConfig,
    *,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """GET ``/api/v3.1/deployments?_size=<limit>``."""
    with open_orchestrator_client(
        config,
        session=session,
        admin=admin,
        insecure=insecure,
    ) as cx:
        r = cx.get(f"/api/v3.1/deployments?_size={limit}")
    if r.status_code != 200:
        raise DapError(f"list deployments failed: HTTP {r.status_code} {r.text[:300]}")
    return r.json().get("items", [])


def delete_deployment(
    config: ClusterConfig,
    deployment_id: str,
    *,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
    force: bool = False,
) -> None:
    """DELETE ``/api/v3.1/deployments/<id>``.

    Without ``force``, deployments with active node instances refuse
    deletion; the operator must run the ``uninstall`` workflow first.
    With ``force``, the orchestrator wipes the deployment record and
    drops node-instance rows even if they say active. Use force only
    when ``uninstall`` itself is wedged.
    """
    url = f"/api/v3.1/deployments/{deployment_id}"
    if force:
        url += "?force=true&delete_logs=true"
    with open_orchestrator_client(
        config,
        session=session,
        admin=admin,
        insecure=insecure,
    ) as cx:
        r = cx.delete(url)
    if r.status_code == 404:
        return
    if r.status_code not in (200, 202, 204):
        raise DapError(f"delete deployment {deployment_id!r} failed: HTTP {r.status_code} {r.text[:300]}")
