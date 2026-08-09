"""Observability queries: alerts and audit-logs.

These dispatch by component: the portal serves them as filtered GETs, while the
orchestrator takes a POST query body. The CLI surface is the same; the verb
picks the right shape from the component.
"""

from __future__ import annotations

from ..context import Invocation
from ..output import render


def _query(inv: Invocation, component: str, path: str, *, filters: dict, limit: int | None) -> str:
    is_portal = inv.registry_component(component) == "portal"
    with inv.client_for(component) as client:
        if is_portal:
            params = {k: v for k, v in filters.items() if v is not None}
            if limit:
                params["limit"] = str(limit)
            data = client.list_all(path, list_key="results", params=params or None)
        else:
            body = {k: v for k, v in filters.items() if v is not None}
            if limit:
                body["limit"] = limit
            resp = client.request("POST", path, json_body=body)
            data = (resp.json() if resp is not None and resp.content else {}) or {}
            if isinstance(data, dict):
                data = data.get("results", data)
    if data is None:
        return ""
    return render(data, inv.output, no_headers=inv.no_headers)


def alerts(inv: Invocation, component: str, *, severity=None, since=None, limit=None) -> str:
    return _query(inv, component, "/rest/v1/alerts", filters={"severity": severity, "from": since}, limit=limit)


def audit_logs(inv: Invocation, component: str, *, username=None, operation=None, limit=None) -> str:
    return _query(
        inv,
        component,
        "/rest/v1/audit-logs",
        filters={"username": username, "operation": operation},
        limit=limit,
    )
