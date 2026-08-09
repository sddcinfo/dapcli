"""Write verbs: create, apply, patch, delete.

Bodies come from ``-f`` (a JSON/YAML manifest, possibly multi-document) or from
imperative ``--set key=value`` pairs. ``apply`` is patch-or-create: it PATCHes
an existing object and falls back to POST when the object is absent.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from ...errors import DapError
from ..context import Invocation
from ..registry import load_registry, resolve_resource


def parse_set(pairs: tuple[str, ...]) -> dict:
    body: dict = {}
    for pair in pairs:
        if "=" not in pair:
            raise ValueError(f"--set expects key=value, got {pair!r}")
        key, value = pair.split("=", 1)
        body[key] = value
    return body


def load_manifests(filename: str) -> list[dict]:
    text = Path(filename).read_text()
    docs = [d for d in yaml.safe_load_all(text) if isinstance(d, dict)]
    if not docs:
        raise ValueError(f"{filename} contains no objects")
    return docs


def _identifier(obj: dict) -> str | None:
    return obj.get("name") or obj.get("id")


def create(inv: Invocation, component: str, resource_token: str, *, filename=None, set_pairs=()) -> str:
    registry = load_registry()
    res = resolve_resource(registry, inv.registry_component(component), resource_token)
    bodies = load_manifests(filename) if filename else [parse_set(set_pairs)]
    out = []
    with inv.client_for(component) as client:
        for body in bodies:
            resp = client.request("POST", res.get_path, json_body=body)
            if resp is None:
                continue  # curl/dry-run preview
            ident = _identifier(resp.json() if resp.content else body) or "?"
            out.append(f"{res.kind} {ident} created")
    return "\n".join(out)


def apply(inv: Invocation, component: str, resource_token: str, *, filename: str) -> str:
    registry = load_registry()
    res = resolve_resource(registry, inv.registry_component(component), resource_token)
    out = []
    with inv.client_for(component) as client:
        for body in load_manifests(filename):
            ident = _identifier(body)
            applied = False
            if ident:
                try:
                    resp = client.request("PATCH", f"{res.get_path}/{ident}", json_body=body)
                    applied = resp is not None or client.options.curl or client.options.dry_run != "none"
                except DapError as e:
                    # Only treat a missing object (404) as "patch-or-create"
                    # falling through to POST. Auth, network, and server
                    # errors must surface rather than silently create.
                    if "HTTP 404" not in str(e):
                        raise
                    applied = False
            if not applied:
                client.request("POST", res.get_path, json_body=body)
            out.append(f"{res.kind} {ident or '?'} applied")
    return "\n".join(out)


def patch(inv: Invocation, component: str, resource_token: str, name: str, *, set_pairs=(), patch_body=None) -> str:
    registry = load_registry()
    res = resolve_resource(registry, inv.registry_component(component), resource_token)
    body = patch_body if patch_body is not None else parse_set(set_pairs)
    with inv.client_for(component) as client:
        resp = client.request("PATCH", f"{res.get_path}/{name}", json_body=body)
    if resp is None:
        return ""
    return f"{res.kind} {name} patched"


def delete(inv: Invocation, component: str, resource_token: str, names: tuple[str, ...]) -> str:
    registry = load_registry()
    res = resolve_resource(registry, inv.registry_component(component), resource_token)
    out = []
    with inv.client_for(component) as client:
        for name in names:
            resp = client.request("DELETE", f"{res.get_path}/{name}")
            if resp is None:
                continue
            out.append(f"{res.kind} {name} deleted")
    return "\n".join(out)
