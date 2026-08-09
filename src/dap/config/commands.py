"""``dap config`` subcommand surface."""

from __future__ import annotations

import json
from pathlib import Path

import click

from ..discovery import derive_orchestrator_url, discover_realm
from ..errors import DapError
from .loader import DEFAULT_CONFIG_PATH, load_config


@click.group()
def config() -> None:
    """Manage cluster configuration."""


@config.command("init")
@click.option(
    "--portal",
    default=None,
    help="Portal base URL, e.g. https://dap-portal.example.com. If omitted, prompted interactively.",
)
@click.option(
    "--name",
    default="default",
    show_default=True,
    help="Short cluster identifier (used as directory key for state files).",
)
@click.option(
    "--orchestrator",
    default=None,
    help="Orchestrator base URL. If omitted, derived by substituting "
    "'dap-portal' -> 'dap-orchestrator' in the portal URL.",
)
@click.option("--realm", default=None, help="Keycloak realm UUID. If omitted, auto-discovered from the portal.")
@click.option("--ca-bundle", default=None, help="Optional PEM CA file for self-signed deployments.")
@click.option("--path", default=str(DEFAULT_CONFIG_PATH), show_default=True)
def config_init(
    portal: str | None, name: str, orchestrator: str | None, realm: str | None, ca_bundle: str | None, path: str
) -> None:
    """Write the per-cluster config.json.

    Only the portal URL is mandatory. Realm UUID and orchestrator URL
    are auto-discovered when not supplied.
    """
    if portal is None:
        portal = click.prompt("Portal URL", type=str).strip()
    portal = portal.rstrip("/")

    orch = (orchestrator or derive_orchestrator_url(portal)).rstrip("/")
    if realm is None:
        click.echo(f"  discovering realm UUID from {portal} ...")
        try:
            realm = discover_realm(portal)
        except DapError as e:
            click.echo(f"  auto-discovery failed: {e}", err=True)
            realm = click.prompt("Realm UUID (paste it from the portal)", type=str).strip()
    click.echo(f"  realm: {realm}")

    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "name": name,
                "portal_url": portal,
                "orchestrator_url": orch,
                "realm": realm,
                "org_id": realm,
                "ca_bundle": ca_bundle,
            },
            indent=2,
        )
        + "\n"
    )
    target.chmod(0o644)
    click.echo(f"  wrote {target}")
    click.echo("  next: `dap auth login`")


@config.command("show")
def config_show() -> None:
    """Print the active config and auth status."""
    cfg = load_config()
    click.echo(f"  cluster      : {cfg.name}")
    click.echo(f"  portal       : {cfg.portal_url}")
    click.echo(f"  orchestrator : {cfg.orchestrator_url}")
    click.echo(f"  realm        : {cfg.realm}")

    # Session status (primary path).
    try:
        from ..auth.session import load_session

        sess = load_session(cfg.name)
        click.echo(f"  session      : present ({len(sess.cookies)} cookie(s))")
    except DapError:
        click.echo("  session      : (not present -- run `dap auth login`)")

    # Admin client status (advanced fallback).
    try:
        from ..bootstrap import load_persisted

        admin = load_persisted(cfg.name)
        click.echo(f"  admin client : {admin.client_id} (role: {admin.role_name})")
    except DapError:
        pass
