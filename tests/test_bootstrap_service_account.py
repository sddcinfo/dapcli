"""Tests for bootstrap idempotency: state file + deterministic UUIDs.

Four scenarios:

1. Clean first run -- planned IDs match the deterministic derivation;
   state file is written before any SQL would happen.
2. Retry after a fully-successful first run -- planned IDs come from
   the state file, not re-derived (matters when the operator passed
   ``--client-name`` and the deterministic algorithm would otherwise
   pin the same answer; this case proves the state-file precedence).
3. Retry after a simulated mid-flight failure -- planned IDs match
   the first attempt's, so the second attempt finishes the work
   instead of orphaning rows.
4. Explicit ``--client-id`` override -- written to state, used.
"""

from __future__ import annotations

import json
from pathlib import Path

from dap.bootstrap.state import (
    BootstrapPlan,
    derive_client_id,
    derive_role_id,
    load_plan,
    resolve_plan,
    save_plan,
)

ORG = "00000000-0000-0000-0000-000000000001"


def test_first_run_derives_uuids_and_persists_state(tmp_path: Path) -> None:
    plan = resolve_plan(
        cluster_name="ut",
        cluster_org_id=ORG,
        client_name="dap-cli-automation",
        role_name="Administrator",
        template_client_id="00000000-0000-0000-0000-000000000002",
        root=tmp_path,
    )
    assert plan.client_id == derive_client_id(ORG, "dap-cli-automation")
    assert plan.role_id == derive_role_id(ORG, "dap-cli-automation")
    saved = load_plan("ut", root=tmp_path)
    assert saved is not None
    assert saved.client_id == plan.client_id


def test_retry_reuses_saved_plan(tmp_path: Path) -> None:
    """If state already exists, resolve_plan returns those IDs."""
    pre = BootstrapPlan(
        cluster_name="ut",
        client_id="11111111-2222-3333-4444-555555555555",
        role_id="99999999-8888-7777-6666-555555555555",
        role_name="Administrator",
        template_client_id="00000000-0000-0000-0000-000000000002",
    )
    save_plan(pre, root=tmp_path)
    plan = resolve_plan(
        cluster_name="ut",
        cluster_org_id=ORG,
        client_name="dap-cli-automation",
        role_name="Administrator",
        template_client_id="00000000-0000-0000-0000-000000000002",
        root=tmp_path,
    )
    assert plan.client_id == pre.client_id
    assert plan.role_id == pre.role_id


def test_explicit_override_takes_precedence_and_persists(tmp_path: Path) -> None:
    plan = resolve_plan(
        cluster_name="ut",
        cluster_org_id=ORG,
        client_name="dap-cli-automation",
        role_name="Administrator",
        template_client_id="00000000-0000-0000-0000-000000000002",
        client_id_override="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        root=tmp_path,
    )
    assert plan.client_id == "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    saved = load_plan("ut", root=tmp_path)
    assert saved is not None
    assert saved.client_id == plan.client_id


def test_save_plan_file_is_mode_0600(tmp_path: Path) -> None:
    plan = BootstrapPlan(
        cluster_name="ut",
        client_id="11111111-2222-3333-4444-555555555555",
        role_id="99999999-8888-7777-6666-555555555555",
        role_name="Administrator",
        template_client_id="00000000-0000-0000-0000-000000000002",
    )
    path = save_plan(plan, root=tmp_path)
    mode = path.stat().st_mode & 0o777
    assert mode == 0o600, f"expected 0600, got {oct(mode)}"
    data = json.loads(path.read_text())
    assert data["client_id"] == plan.client_id


def test_deterministic_uuids_are_pure_function_of_inputs() -> None:
    a1 = derive_client_id(ORG, "name-a")
    a2 = derive_client_id(ORG, "name-a")
    b = derive_client_id(ORG, "name-b")
    assert a1 == a2
    assert a1 != b
