"""Observability verbs: logs and events.

Deployments and executions expose log and event sub-collections. Both follow
the ``{path}/{name}/{logs|events}`` shape; ``--tail`` limits the output.
"""

from __future__ import annotations

from ..context import Invocation
from ..output import render
from ..registry import load_registry, resolve_resource


def _subcollection(inv, component, resource_token, name, sub, list_key="results", tail=None):
    registry = load_registry()
    res = resolve_resource(registry, inv.registry_component(component), resource_token)
    with inv.client_for(component) as client:
        data = client.list_all(f"{res.get_path}/{name}/{sub}", list_key=list_key)
    if isinstance(data, list) and tail:
        data = data[-tail:]
    return data


def logs(inv: Invocation, component: str, resource_token: str, name: str, *, tail: int | None = None) -> str:
    data = _subcollection(inv, component, resource_token, name, "logs", tail=tail)
    if data is None:
        return ""
    if isinstance(data, list) and data and not isinstance(data[0], dict):
        return "\n".join(str(x) for x in data)
    return render(data, inv.output, no_headers=inv.no_headers)


def events(inv: Invocation, component: str, resource_token: str, name: str, *, tail: int | None = None) -> str:
    data = _subcollection(inv, component, resource_token, name, "events", tail=tail)
    if data is None:
        return ""
    return render(data, inv.output, no_headers=inv.no_headers)
