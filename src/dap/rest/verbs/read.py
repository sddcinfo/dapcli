"""Read verbs: get, describe, api-resources, explain.

``api-resources`` and ``explain`` are answered entirely from the client-side
registry (the platform ships no discovery endpoint). ``get`` and ``describe``
issue the list/item call using the resource's endpoint path.
"""

from __future__ import annotations

from ..context import Invocation
from ..output import render
from ..registry import Registry, Resource, load_registry, resolve_resource


def _query_params(resource: Resource) -> dict | None:
    if not resource.default_query:
        return None
    out: dict[str, str] = {}
    for pair in resource.default_query.split("&"):
        if "=" in pair:
            k, v = pair.split("=", 1)
            out[k] = v
    return out


def get(inv: Invocation, component: str, resource_token: str, name: str | None = None) -> str:
    registry = load_registry()
    res = resolve_resource(registry, inv.registry_component(component), resource_token)
    with inv.client_for(component) as client:
        if name:
            data = client.get_json(f"{res.get_path}/{name}")
        else:
            data = client.list_all(res.get_path, list_key=res.list_key, params=_query_params(res))
    if data is None:
        return ""
    return render(data, inv.output, no_headers=inv.no_headers)


def describe(inv: Invocation, component: str, resource_token: str, name: str) -> str:
    registry = load_registry()
    res = resolve_resource(registry, inv.registry_component(component), resource_token)
    with inv.client_for(component) as client:
        data = client.get_json(f"{res.get_path}/{name}")
    if data is None:
        return f"{res.kind} {name!r} not found"
    # describe is always a full structured dump regardless of -o
    return render(data, "yaml")


def api_resources(inv: Invocation, component: str, *, wide: bool = False) -> str:
    registry = load_registry()
    rows = []
    for res in registry.for_component(inv.registry_component(component)):
        rows.append(
            {
                "name": res.name,
                "shortnames": ",".join(res.shortnames),
                "kind": res.kind,
                "verbs": "[" + ",".join(res.verbs) + "]",
            }
        )
    rows.sort(key=lambda r: r["name"])
    cols = ["name", "shortnames", "kind", "verbs"]
    return render(rows, "wide" if wide else "table", no_headers=inv.no_headers, columns=cols)


def explain(inv: Invocation, component: str, resource_token: str) -> str:
    registry = load_registry()
    res = resolve_resource(registry, inv.registry_component(component), resource_token)
    lines = [
        f"KIND:        {res.kind}",
        f"NAME:        {res.name}",
        f"COMPONENT:   {res.component}",
        f"ENDPOINT:    {res.get_path or '(no list endpoint)'}",
        f"SHORTNAMES:  {', '.join(res.shortnames) or '-'}",
        f"VERBS:       {', '.join(res.verbs)}",
    ]
    return "\n".join(lines)


def lookup(registry: Registry, component: str, token: str) -> Resource | None:
    return registry.lookup(component, token)
