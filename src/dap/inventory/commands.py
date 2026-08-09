"""``dap inventory`` subcommand surface."""

from __future__ import annotations

import click

from ..auth.session import load_session
from ..config import load_config
from ..errors import DapError
from ..secret_input import read_secret
from .client import list_endpoints, onboard_bmc
from .models import BmcEndpoint


def _portal_bearer() -> str | None:
    """Mint (or reuse) the portal client-credentials token, raw, or None.

    The orchestrator's ``/api/v2/endpoints`` filter accepts a portal-issued
    token presented as a raw ``Authorization`` header. This is the primary
    path; it self-heals on expiry via the rest layer's TokenProvider.
    """
    try:
        from ..rest.auth import TokenProvider
        from ..rest.config import load_config as load_rest_config
        from ..rest.config import resolve_binding
        from ..rest.credentials import CredentialStore

        rcfg = load_rest_config()
        binding = resolve_binding(rcfg, "portal")
        return TokenProvider(rcfg, CredentialStore()).bearer(binding)
    except DapError:
        return None


def _resolve_auth(cluster_name: str):
    """Return ``(bearer, session, admin)`` to pass to the inventory client.

    Prefer a portal-minted raw bearer (accepted by ``/api/v2/endpoints`` and
    self-healing on expiry). Fall back to a persisted login session, then to a
    persisted admin client.
    """
    bearer = _portal_bearer()
    if bearer:
        return bearer, None, None
    try:
        return None, load_session(cluster_name), None
    except DapError:
        pass
    try:
        from ..bootstrap import load_persisted

        return None, None, load_persisted(cluster_name)
    except DapError as e:
        raise DapError("no auth available. Run `dap auth login` first.") from e


@click.group()
def inventory() -> None:
    """Manage Redfish endpoints in the orchestrator inventory."""


@inventory.command("list")
@click.option("--limit", default=100, show_default=True)
def inventory_list(limit: int) -> None:
    """List orchestrator-managed endpoints."""
    cfg = load_config()
    bearer, session, admin = _resolve_auth(cfg.name)
    rows = list_endpoints(cfg, bearer=bearer, session=session, admin=admin, limit=limit)
    if not rows:
        click.echo("  (no endpoints registered)")
        return
    for r in rows:
        click.echo(f"  {r.get('id', '?'):36s}  {r.get('name', '(noname)'):30s}  {r.get('address', '?')}")


@inventory.command("onboard-bmc")
@click.option("--hostname", required=True, help="The endpoint name shown in the portal.")
@click.option("--bmc-ip", required=True, help="The BMC's IPv4 (the orchestrator stores https://<ip>).")
@click.option("--bmc-username", default="admin", show_default=True)
@click.option(
    "--bmc-password-stdin",
    is_flag=True,
    default=False,
    help="Read the BMC password from stdin (for scripts; never appears in argv).",
)
@click.option(
    "--bmc-password-file",
    type=click.Path(dir_okay=False),
    default=None,
    help="Read the BMC password from a file (whitespace trimmed).",
)
@click.option(
    "--vendor",
    required=True,
    help="Free-text vendor label (Dell, Supermicro, HPE, Lenovo, ...). "
    "The orchestrator surfaces this in the inventory UI without "
    "validating against a vocabulary.",
)
@click.option("--model", default=None, help="Optional vendor model string for the inventory UI.")
@click.option("--tag", "tags", multiple=True, help="Repeat to attach multiple tags.")
def inventory_onboard(
    hostname: str,
    bmc_ip: str,
    bmc_username: str,
    bmc_password_stdin: bool,
    bmc_password_file: str | None,
    vendor: str,
    model: str | None,
    tags: tuple[str, ...],
) -> None:
    """Register a single BMC. Idempotent; re-run is PATCH not duplicate.

    The BMC password is read via interactive hidden prompt by
    default, or from stdin / a file when scripted. The value is
    NEVER accepted on the command line or through env vars.
    """
    cfg = load_config()
    bearer, session, admin = _resolve_auth(cfg.name)
    pwd = read_secret(
        via_stdin=bmc_password_stdin,
        via_file=bmc_password_file,
        prompt=f"BMC password for {hostname!r}",
        label="bmc-password",
    )
    bmc = BmcEndpoint(
        hostname=hostname,
        ip=bmc_ip,
        username=bmc_username,
        password=pwd,
        vendor=vendor,
        model=model,
        tags=tags,
    )
    row = onboard_bmc(cfg, bmc, bearer=bearer, session=session, admin=admin)
    click.echo(f"  ok -> id={row.get('id', '?')}, name={hostname}, address=https://{bmc_ip}")
