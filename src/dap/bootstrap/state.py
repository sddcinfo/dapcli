"""Idempotency state for the admin-client bootstrap.

The bootstrap helper inserts three rows into iam-mgmt-svc postgres
(role, client, client_roles link). A partial failure between them
strands resources without manual cleanup. To make every retry safe,
the planned UUIDs are persisted to disk BEFORE any SQL mutation, so a
re-run reads them back and re-uses them instead of generating fresh
IDs that would orphan the first attempt's rows.

UUIDs are derived deterministically from durable inputs (``uuid.uuid5``
on ``cluster_org_id + client_name``). Two operators running with the
same ``(cluster, client_name)`` on the same install converge on the
same UUIDs; the deterministic derivation also means that even with no
state file the run is still idempotent against the database (because
each INSERT uses ``WHERE NOT EXISTS``).

The state file is only an explicit memo so callers can introspect what
will happen before mutation, and so an interactive retry shows the
operator the same IDs as the first attempt.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from pathlib import Path


def _state_dir() -> Path:
    return Path.home() / ".config" / "dap-cli" / "bootstrap-state"


@dataclass(frozen=True)
class BootstrapPlan:
    """The UUIDs and template references that an upcoming bootstrap will use."""

    cluster_name: str
    client_id: str
    role_id: str
    role_name: str
    template_client_id: str


def derive_client_id(cluster_org_id: str, client_name: str) -> str:
    """Deterministic client UUID. Same (org, name) always yields the same id."""
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{cluster_org_id}:{client_name}"))


def derive_role_id(cluster_org_id: str, client_name: str) -> str:
    """Deterministic role UUID, paired with :func:`derive_client_id`."""
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{cluster_org_id}:{client_name}:role"))


def plan_path(cluster_name: str, *, root: Path | None = None) -> Path:
    """File path where this cluster's plan is persisted."""
    base = root if root is not None else _state_dir()
    return base / f"{cluster_name}.json"


def load_plan(cluster_name: str, *, root: Path | None = None) -> BootstrapPlan | None:
    """Read a previously-persisted plan. Returns None if absent."""
    target = plan_path(cluster_name, root=root)
    if not target.exists():
        return None
    data = json.loads(target.read_text())
    return BootstrapPlan(
        cluster_name=data["cluster_name"],
        client_id=data["client_id"],
        role_id=data["role_id"],
        role_name=data["role_name"],
        template_client_id=data["template_client_id"],
    )


def save_plan(plan: BootstrapPlan, *, root: Path | None = None) -> Path:
    """Persist the plan atomically. Mode 0600. Returns the file path."""
    target = plan_path(plan.cluster_name, root=root)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(
            {
                "cluster_name": plan.cluster_name,
                "client_id": plan.client_id,
                "role_id": plan.role_id,
                "role_name": plan.role_name,
                "template_client_id": plan.template_client_id,
            },
            indent=2,
        )
        + "\n"
    )
    tmp.chmod(0o600)
    tmp.replace(target)
    return target


def resolve_plan(
    cluster_name: str,
    cluster_org_id: str,
    client_name: str,
    role_name: str,
    template_client_id: str,
    *,
    client_id_override: str | None = None,
    role_id_override: str | None = None,
    root: Path | None = None,
) -> BootstrapPlan:
    """Return the plan to use for this bootstrap, persisting if new.

    Precedence: explicit overrides > saved plan > deterministic derivation.
    Every code path persists the resulting plan before returning so callers
    can rely on it being on disk before any mutation.
    """
    existing = load_plan(cluster_name, root=root)
    cid = (
        client_id_override
        or (existing.client_id if existing else None)
        or derive_client_id(cluster_org_id, client_name)
    )
    rid = role_id_override or (existing.role_id if existing else None) or derive_role_id(cluster_org_id, client_name)
    plan = BootstrapPlan(
        cluster_name=cluster_name,
        client_id=cid,
        role_id=rid,
        role_name=role_name,
        template_client_id=template_client_id,
    )
    save_plan(plan, root=root)
    return plan
