"""``dap auth`` subcommand surface.

Primary path is ``dap auth login`` (interactive browser OIDC). The
advanced ``dap auth bootstrap-service-account`` is registered by
``dap.bootstrap.commands`` for installs where the portal OIDC
callback is broken; see ``docs/chart-bugs.md``.

Passwords are NEVER accepted on argv or through environment
variables. The login command prompts via ``hide_input=True`` (TTY),
reads via ``--password-stdin`` (script), or reads via
``--password-file PATH`` (managed file).
"""

from __future__ import annotations

import json

import click

from ..config import load_config
from ..secret_input import read_secret
from .browser import browser_login
from .session import build_session, save_session
from .token import mint_onprem_token


@click.group()
def auth() -> None:
    """Authentication helpers."""


@auth.command("login")
@click.option(
    "--username",
    default=None,
    help="Admin username. If omitted, prompted interactively.",
)
@click.option(
    "--password-stdin",
    is_flag=True,
    default=False,
    help="Read the admin password from stdin (for scripts).",
)
@click.option(
    "--password-file",
    type=click.Path(dir_okay=False),
    default=None,
    help="Read the admin password from a file (whitespace trimmed).",
)
def auth_login(username: str | None, password_stdin: bool, password_file: str | None) -> None:
    """Log in to the portal and persist a session for subsequent commands.

    The password is read via interactive hidden prompt by default,
    or from stdin / a file when scripted. It is NEVER accepted on
    the command line or through environment variables.
    """
    cfg = load_config()
    user = username or click.prompt("admin username", type=str)
    pwd = read_secret(
        via_stdin=password_stdin,
        via_file=password_file,
        prompt=f"admin password for {user!r}",
        label="password",
    )
    state = browser_login(cfg, user, pwd)
    session = build_session(cfg.name, cfg.portal_url, state.cookies)
    written = save_session(session)
    click.echo(f"  logged in as {user}; session saved -> {written}")


@auth.command("mint-token")
@click.option("--show-claims/--no-show-claims", default=False)
def auth_mint(show_claims: bool) -> None:
    """Mint an OIDC token using a persisted admin client.

    Only useful after ``dap auth bootstrap-service-account`` or
    ``dap auth import-client-credentials`` has been run; the primary
    login path (``dap auth login``) does not produce a Bearer token.
    """
    from ..bootstrap import load_persisted

    cfg = load_config()
    admin = load_persisted(cfg.name)
    tok = mint_onprem_token(
        cfg,
        client_id=admin.client_id,
        client_secret=admin.client_secret,
    )
    click.echo(tok.raw)
    if show_claims:
        click.echo("\n# claims:", err=True)
        click.echo(json.dumps(tok.claims, indent=2), err=True)
