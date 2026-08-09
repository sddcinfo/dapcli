"""``dap deployment`` subcommand surface."""

from __future__ import annotations

import click

from ..auth.session import load_session
from ..blueprint.client import (
    execute_workflow,
    wait_execution,
)
from ..bootstrap import load_persisted
from ..config import load_config
from ..errors import DapError
from .client import delete_deployment, list_deployments


def _resolve_auth(cluster_name: str):
    try:
        return load_session(cluster_name), None
    except DapError:
        pass
    try:
        return None, load_persisted(cluster_name)
    except DapError as e:
        raise DapError("no auth available. Run `dap auth login` or `dap auth import-client-credentials` first.") from e


@click.group()
def deployment() -> None:
    """Manage DAP deployments (instances of blueprints)."""


@deployment.command("list")
@click.option("--limit", default=200, show_default=True)
def deployment_list(limit: int) -> None:
    """List deployments."""
    cfg = load_config()
    session, admin = _resolve_auth(cfg.name)
    rows = list_deployments(cfg, session=session, admin=admin, limit=limit)
    if not rows:
        click.echo("  (no deployments)")
        return
    for r in rows:
        click.echo(f"  {r.get('id', '?'):40s}  blueprint={r.get('blueprint_id', '?')}")


@deployment.command("uninstall")
@click.argument("deployment_id")
def deployment_uninstall(deployment_id: str) -> None:
    """Run the `uninstall` workflow against DEPLOYMENT_ID.

    Drains the deployment's node instances so a subsequent `delete`
    succeeds without `--force`.
    """
    cfg = load_config()
    session, admin = _resolve_auth(cfg.name)
    click.echo(f"starting uninstall workflow on {deployment_id!r}")
    exe = execute_workflow(
        cfg,
        deployment_id,
        "uninstall",
        session=session,
        admin=admin,
    )
    result = wait_execution(cfg, exe["id"], session=session, admin=admin)
    click.echo(f"  execution {exe['id']} terminated: {result.get('status')}")


@deployment.command("delete")
@click.argument("deployment_id")
@click.option(
    "--force",
    is_flag=True,
    default=False,
    help="Force-delete even if the deployment has active node instances. Use when `uninstall` itself is wedged.",
)
def deployment_delete(deployment_id: str, force: bool) -> None:
    """Delete DEPLOYMENT_ID (must be uninstalled first unless --force)."""
    cfg = load_config()
    session, admin = _resolve_auth(cfg.name)
    delete_deployment(
        cfg,
        deployment_id,
        session=session,
        admin=admin,
        force=force,
    )
    click.echo(f"  deleted deployment {deployment_id!r}")
