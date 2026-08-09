"""Higher-level verbs: action, wait, diff, edit.

These build on the resource's endpoint path:

- ``action`` invokes a named sub-operation (POST ``{path}/{name}/{action}``).
- ``wait`` polls the item until a status field matches the requested condition.
- ``diff`` shows a unified diff of a local manifest against the live object.
- ``edit`` round-trips the live object through ``$EDITOR`` and PATCHes changes.
"""

from __future__ import annotations

import difflib
import os
import subprocess
import tempfile
import time
from pathlib import Path

import yaml

from ..context import Invocation
from ..registry import load_registry, resolve_resource
from .write import parse_set

_STATUS_FIELDS = ("status", "state", "provisioning_state", "phase")


def action(inv: Invocation, component: str, resource_token: str, name: str, action_name: str, *, set_pairs=()) -> str:
    registry = load_registry()
    res = resolve_resource(registry, inv.registry_component(component), resource_token)
    body = parse_set(set_pairs) if set_pairs else None
    with inv.client_for(component) as client:
        resp = client.request("POST", f"{res.get_path}/{name}/{action_name}", json_body=body)
    if resp is None:
        return ""
    return f"{res.kind} {name}: action {action_name!r} invoked"


def _condition_met(obj: dict, expected: str) -> bool:
    want = expected.lower()
    return any(str(obj.get(field, "")).lower() == want for field in _STATUS_FIELDS)


def wait(
    inv: Invocation,
    component: str,
    resource_token: str,
    name: str,
    *,
    condition: str,
    timeout: float = 30.0,
    interval: float = 2.0,
    sleep=time.sleep,
) -> str:
    registry = load_registry()
    res = resolve_resource(registry, inv.registry_component(component), resource_token)
    expected = condition.split("=", 1)[1] if "=" in condition else condition
    deadline = timeout
    with inv.client_for(component) as client:
        elapsed = 0.0
        while True:
            obj = client.get_json(f"{res.get_path}/{name}")
            if isinstance(obj, dict) and _condition_met(obj, expected):
                return f"{res.kind} {name} met condition {expected!r}"
            if elapsed >= deadline:
                return f"timed out waiting for {res.kind} {name} to reach {expected!r}"
            sleep(interval)
            elapsed += interval


def _strip_server_fields(obj: dict) -> dict:
    drop = {"created", "last_modified", "sync_time", "revision", "resource_version"}
    return {k: v for k, v in obj.items() if k not in drop}


def diff(inv: Invocation, component: str, resource_token: str, *, filename: str) -> str:
    registry = load_registry()
    res = resolve_resource(registry, inv.registry_component(component), resource_token)
    local = yaml.safe_load(Path(filename).read_text())
    ident = local.get("name") or local.get("id")
    with inv.client_for(component) as client:
        live = client.get_json(f"{res.get_path}/{ident}") if ident else None
    live_text = yaml.safe_dump(_strip_server_fields(live or {}), sort_keys=True)
    local_text = yaml.safe_dump(_strip_server_fields(local), sort_keys=True)
    out = difflib.unified_diff(
        live_text.splitlines(keepends=True),
        local_text.splitlines(keepends=True),
        fromfile=f"live/{ident}",
        tofile=f"local/{ident}",
    )
    return "".join(out).rstrip("\n")


def edit(inv: Invocation, component: str, resource_token: str, name: str, *, editor=None, run=subprocess.run) -> str:
    registry = load_registry()
    res = resolve_resource(registry, inv.registry_component(component), resource_token)
    with inv.client_for(component) as client:
        live = client.get_json(f"{res.get_path}/{name}")
        if not isinstance(live, dict):
            return f"{res.kind} {name!r} not found"
        original = yaml.safe_dump(live, sort_keys=True)
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
            f.write(original)
            tmp = f.name
        editor = editor or os.environ.get("EDITOR") or os.environ.get("VISUAL") or "vi"
        run([editor, tmp], check=True)
        edited_text = Path(tmp).read_text()
        if edited_text == original:
            return f"{res.kind} {name}: no changes"
        edited = yaml.safe_load(edited_text)
        client.request("PATCH", f"{res.get_path}/{name}", json_body=edited)
    return f"{res.kind} {name} edited"
