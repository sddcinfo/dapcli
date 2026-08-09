"""Reconcile-first helpers. Mutating operations call these first so a
retry adopts an existing resource instead of duplicating it.
"""

from __future__ import annotations

from .govc import GovcClient, GovcError


def find_vm_by_name(govc: GovcClient, name: str) -> str | None:
    """Return the VM's managed-object id, or None if no VM with this name exists."""
    try:
        out = govc.run("vm.info", name, json_out=True)
    except GovcError as e:
        if "not found" in (e.stderr or "").lower():
            return None
        raise
    if not isinstance(out, dict):
        return None
    vms = out.get("virtualMachines") or out.get("VirtualMachines") or []
    if not vms:
        return None
    self_ref = vms[0].get("self") or vms[0].get("Self") or {}
    return self_ref.get("value") or self_ref.get("Value")


def find_snapshot_by_name(govc: GovcClient, vm_name: str, snapshot_name: str) -> str | None:
    """Return the snapshot's managed-object id, or None."""
    try:
        out = govc.run("snapshot.tree", "-vm", vm_name, "-i", "-D", json_out=True)
    except GovcError as e:
        if "not found" in (e.stderr or "").lower():
            return None
        raise
    return _walk_snapshot_tree(out, snapshot_name.lower())


def _walk_snapshot_tree(node, want: str) -> str | None:
    if isinstance(node, list):
        for item in node:
            found = _walk_snapshot_tree(item, want)
            if found:
                return found
        return None
    if isinstance(node, dict):
        name = (node.get("name") or node.get("Name") or "").lower()
        if name == want:
            snap = node.get("snapshot") or node.get("Snapshot") or {}
            moid = snap.get("value") or snap.get("Value")
            if moid:
                return moid
        for key in ("childSnapshotList", "ChildSnapshotList", "children", "Children"):
            child = node.get(key)
            if child:
                found = _walk_snapshot_tree(child, want)
                if found:
                    return found
    return None
