"""Metadata verbs: tag, untag, search.

Tags are key=value pairs attached to a resource instance. ``search`` is a
global full-text query exposed by each component.
"""

from __future__ import annotations

from ..context import Invocation
from ..output import render
from ..registry import load_registry, resolve_resource
from .write import parse_set


def tag(inv: Invocation, component: str, resource_token: str, name: str, pairs: tuple[str, ...]) -> str:
    registry = load_registry()
    res = resolve_resource(registry, inv.registry_component(component), resource_token)
    body = {"tags": parse_set(pairs)}
    with inv.client_for(component) as client:
        resp = client.request("POST", f"{res.get_path}/{name}/tags", json_body=body)
    if resp is None:
        return ""
    return f"{res.kind} {name}: tagged {', '.join(pairs)}"


def untag(inv: Invocation, component: str, resource_token: str, name: str, keys: tuple[str, ...]) -> str:
    registry = load_registry()
    res = resolve_resource(registry, inv.registry_component(component), resource_token)
    out = []
    with inv.client_for(component) as client:
        for key in keys:
            resp = client.request("DELETE", f"{res.get_path}/{name}/tags/{key}")
            if resp is not None:
                out.append(f"{res.kind} {name}: untagged {key}")
    return "\n".join(out)


def search(inv: Invocation, component: str, query: str) -> str:
    path = "/rest/v1/search"
    with inv.client_for(component) as client:
        data = client.list_all(path, list_key="results", params={"q": query})
    if data is None:
        return ""
    return render(data, inv.output, no_headers=inv.no_headers)
