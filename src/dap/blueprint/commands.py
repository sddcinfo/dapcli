"""``dap blueprint`` subcommand surface."""

from __future__ import annotations

import json
from pathlib import Path

import click

from ..auth.session import load_session
from ..bootstrap import load_persisted
from ..config import load_config
from ..errors import DapError
from .client import (
    create_deployment,
    delete_blueprint,
    execute_workflow,
    fetch_events,
    fetch_runtime_properties,
    latest_execution,
    list_blueprints,
    redact_runtime_properties,
    upload_blueprint,
    wait_execution,
)


def _resolve_auth(cluster_name: str):
    """Same resolver pattern as inventory: prefer browser session,
    fall back to a persisted service account.
    """
    try:
        return load_session(cluster_name), None
    except DapError:
        pass
    try:
        return None, load_persisted(cluster_name)
    except DapError as e:
        raise DapError("no auth available. Run `dap auth login` or `dap auth import-client-credentials` first.") from e


def _parse_inputs(inputs: str | None, inputs_file: str | None) -> dict:
    """Merge ``--inputs '<json>'`` (inline) on top of ``--inputs-file FILE``."""
    merged: dict = {}
    if inputs_file:
        with open(inputs_file) as fh:
            text = fh.read()
        try:
            merged.update(json.loads(text))
        except json.JSONDecodeError:
            try:
                import yaml  # type: ignore[import-untyped]

                merged.update(yaml.safe_load(text) or {})
            except ImportError as e:
                raise DapError("--inputs-file is YAML but PyYAML is not installed.") from e
    if inputs:
        merged.update(json.loads(inputs))
    return merged


@click.group()
def blueprint() -> None:
    """Upload, deploy, and run DAP blueprints."""


@blueprint.command("list")
@click.option("--limit", default=100, show_default=True)
def blueprint_list(limit: int) -> None:
    """List blueprints uploaded to the orchestrator."""
    cfg = load_config()
    session, admin = _resolve_auth(cfg.name)
    rows = list_blueprints(cfg, session=session, admin=admin, limit=limit)
    if not rows:
        click.echo("  (no blueprints uploaded)")
        return
    for r in rows:
        click.echo(f"  {r.get('id', '?'):40s}  state={r.get('state', '?'):10s}  main={r.get('main_file_name', '?')}")


@blueprint.command("upload")
@click.argument("source", type=click.Path(file_okay=False, exists=True))
@click.option("--id", "blueprint_id", default=None, help="Blueprint id. Defaults to the source-directory basename.")
@click.option(
    "--main-file",
    "main_file",
    default="blueprint.yaml",
    show_default=True,
    help="Main blueprint YAML file inside the source dir.",
)
def blueprint_upload(source: str, blueprint_id: str | None, main_file: str) -> None:
    """Tar SOURCE and PUT it as a blueprint."""
    src = Path(source).resolve()
    bp_id = blueprint_id or src.name
    cfg = load_config()
    session, admin = _resolve_auth(cfg.name)
    click.echo(f"uploading {src} as blueprint {bp_id!r} (main={main_file})")
    body = upload_blueprint(
        cfg,
        src,
        bp_id,
        main_file,
        session=session,
        admin=admin,
    )
    click.echo(f"  uploaded: state={body.get('state')} main_file_name={body.get('main_file_name')}")


@blueprint.command("reload")
@click.argument("deployment_id")
@click.option(
    "--parameters",
    "params_json",
    default=None,
    help="Inline JSON object of workflow parameters (e.g. run_data overrides).",
)
@click.option("--workflow", default="reload_ansible_playbook", show_default=True)
def blueprint_reload(deployment_id: str, params_json: str | None, workflow: str) -> None:
    """Re-run the playbook against an existing deployment, fast.

    The first install of a deployment provisions a fresh ansible-core
    venv inside mgmtworker (8-15 min). The orchestrator caches that
    venv under the deployment id, so re-running the playbook on the
    SAME deployment finishes in 30-90s. ``reload`` exists for that
    iteration loop: change the blueprint or inputs, re-upload, then
    reload -- no need to delete+recreate the deployment and pay the
    cold-start cost again.

    Drives the ansible-plugin's built-in ``reload_ansible_playbook``
    workflow by default; override with ``--workflow`` if a custom
    workflow is registered.
    """
    cfg = load_config()
    session, admin = _resolve_auth(cfg.name)
    params = json.loads(params_json) if params_json else None
    click.echo(f"reloading {deployment_id!r} via workflow {workflow!r}")
    exe = execute_workflow(
        cfg,
        deployment_id,
        workflow,
        parameters=params,
        session=session,
        admin=admin,
    )
    exe_id = exe["id"]
    click.echo(f"  execution {exe_id} started; polling...")
    result = wait_execution(cfg, exe_id, session=session, admin=admin)
    click.echo(f"  execution {exe_id} terminated: {result.get('status')}")

    nodes = fetch_runtime_properties(cfg, deployment_id, session=session, admin=admin)
    for ni in nodes:
        rp = ni.get("runtime_properties") or {}
        if rp:
            redacted = redact_runtime_properties(rp)
            click.echo(f"\nnode {ni.get('node_id')!r} runtime_properties:")
            click.echo(json.dumps(redacted, indent=2, sort_keys=True)[:4000])


@blueprint.command("deploy")
@click.argument("deployment_id")
@click.option("--blueprint", "blueprint_id", required=True, help="Blueprint id to deploy.")
@click.option("--inputs", "inputs_json", default=None, help="Inline JSON inputs object.")
@click.option(
    "--inputs-file", type=click.Path(exists=True, dir_okay=False), default=None, help="JSON or YAML file of inputs."
)
@click.option("--workflow", default="install", show_default=True, help="Workflow id to run after deployment creation.")
def blueprint_deploy(
    deployment_id: str, blueprint_id: str, inputs_json: str | None, inputs_file: str | None, workflow: str
) -> None:
    """Create a deployment + run a workflow against it."""
    inputs = _parse_inputs(inputs_json, inputs_file)
    cfg = load_config()
    session, admin = _resolve_auth(cfg.name)

    click.echo(f"creating deployment {deployment_id!r} from {blueprint_id!r}")
    create_deployment(
        cfg,
        deployment_id,
        blueprint_id,
        inputs,
        session=session,
        admin=admin,
    )

    click.echo(f"starting workflow {workflow!r}")
    exe = execute_workflow(
        cfg,
        deployment_id,
        workflow,
        session=session,
        admin=admin,
    )
    exe_id = exe["id"]
    click.echo(f"  execution {exe_id} started; polling...")
    result = wait_execution(cfg, exe_id, session=session, admin=admin)
    click.echo(f"  execution {exe_id} terminated: {result.get('status')}")

    nodes = fetch_runtime_properties(
        cfg,
        deployment_id,
        session=session,
        admin=admin,
    )
    for ni in nodes:
        rp = ni.get("runtime_properties") or {}
        if rp:
            redacted = redact_runtime_properties(rp)
            click.echo(f"\nnode {ni.get('node_id')!r} runtime_properties:")
            click.echo(json.dumps(redacted, indent=2, sort_keys=True)[:4000])


@blueprint.command("logs")
@click.argument("deployment_id")
@click.option(
    "--execution-id",
    "execution_id",
    default=None,
    help="Specific execution id. Defaults to the latest execution for the deployment.",
)
@click.option("--limit", default=200, show_default=True, help="Maximum number of events to fetch.")
def blueprint_logs(deployment_id: str, execution_id: str | None, limit: int) -> None:
    """Print the events for DEPLOYMENT_ID's latest (or specified) execution."""
    cfg = load_config()
    session, admin = _resolve_auth(cfg.name)
    if execution_id is None:
        exe = latest_execution(
            cfg,
            deployment_id,
            session=session,
            admin=admin,
        )
        if exe is None:
            raise DapError(f"no executions found for deployment {deployment_id!r}.")
        execution_id = exe["id"]
        click.echo(
            f"# latest execution for {deployment_id!r}: {execution_id} "
            f"(workflow={exe.get('workflow_id')}, status={exe.get('status')})"
        )
    events = fetch_events(
        cfg,
        execution_id,
        session=session,
        admin=admin,
        size=limit,
    )
    for ev in events:
        ts = (ev.get("reported_timestamp") or "")[11:19]
        kind = ev.get("event_type") or ev.get("level") or "?"
        msg = (ev.get("message") or "").splitlines()[0] if ev.get("message") else ""
        click.echo(f"[{ts}] [{kind}] {msg}")


@blueprint.command("delete")
@click.argument("blueprint_id")
@click.option("--force", is_flag=True, default=False, help="Delete even if deployments still reference this blueprint.")
def blueprint_delete(blueprint_id: str, force: bool) -> None:
    """Delete a blueprint."""
    cfg = load_config()
    session, admin = _resolve_auth(cfg.name)
    delete_blueprint(
        cfg,
        blueprint_id,
        session=session,
        admin=admin,
        force=force,
    )
    click.echo(f"  deleted blueprint {blueprint_id!r}")
