"""``dap secret`` subcommand surface.

The secret VALUE never appears on the command line and never goes
through an environment variable. Three channels are accepted, ranked
by safety:

1. **Interactive prompt (default, when stdin is a TTY).** Click's
   ``hide_input=True`` reads from the terminal directly via getpass;
   the value never lands in shell history, argv, env, or any captured
   log. This is the recommended path for human operators.
2. ``--value-stdin`` -- pipe the value into the process's stdin.
   Suitable for scripts (e.g. ``pass show bmc/admin | dap secret
   put dap_bmc_password --value-stdin``).
3. ``--value-file PATH`` -- read the value from a file (whitespace
   trimmed). Useful when the value already lives in an
   access-controlled file on disk; the file path is the operator's
   responsibility to clean up.

The deliberately-absent channels:

- ``--value <plaintext>`` is not accepted. Argv is exposed in
  ``/proc/<pid>/cmdline`` (world-readable on Linux); the secret would
  leak to any UID that can read /proc.
- Environment variables are not accepted. They survive in shell
  history when set via ``export``, are inherited by every
  subprocess, and are frequently dumped by error reporters / crash
  collectors.
"""

from __future__ import annotations

import click

from ..auth.session import load_session
from ..bootstrap import load_persisted
from ..config import load_config
from ..errors import DapError
from ..secret_input import read_secret
from .client import (
    delete_secret as delete_secret_api,
)
from .client import (
    get_secret_meta,
    list_secrets,
    upsert_secret,
)


def _resolve_auth(cluster_name: str):
    try:
        return load_session(cluster_name), None
    except DapError:
        pass
    try:
        return None, load_persisted(cluster_name)
    except DapError as e:
        raise DapError("no auth available. Run `dap auth login` or `dap auth import-client-credentials` first.") from e


@click.group("secret")
def secret() -> None:
    """Manage DAP secrets (server-side encrypted)."""


@secret.command("list")
@click.option("--limit", default=200, show_default=True)
def secret_list(limit: int) -> None:
    """List secret keys + visibility. Values are NEVER printed."""
    cfg = load_config()
    session, admin = _resolve_auth(cfg.name)
    rows = list_secrets(cfg, session=session, admin=admin, limit=limit)
    if not rows:
        click.echo("  (no secrets registered)")
        return
    for r in rows:
        hidden = "hidden" if r.get("is_hidden_value") else "visible"
        click.echo(f"  {r.get('key', '?'):40s}  {hidden:8s}  visibility={r.get('visibility', '?')}")


@secret.command("put")
@click.argument("key")
@click.option(
    "--value-stdin",
    is_flag=True,
    default=False,
    help="Read the secret value from stdin (for scripts; never appears in argv).",
)
@click.option(
    "--value-file",
    type=click.Path(dir_okay=False),
    default=None,
    help="Read the secret value from a file (whitespace trimmed).",
)
@click.option(
    "--visible",
    is_flag=True,
    default=False,
    help="Allow the orchestrator to return the value on GET (default: is_hidden_value=true).",
)
def secret_put(key: str, value_stdin: bool, value_file: str | None, visible: bool) -> None:
    """Create or rotate the secret KEY. Idempotent.

    Default behaviour prompts for the value with input hidden (like
    `ssh-add` or `sudo`). For scripted runs, pipe via stdin or point
    at a file. The value is NEVER accepted on the command line.
    """
    cfg = load_config()
    session, admin = _resolve_auth(cfg.name)
    value = read_secret(
        via_stdin=value_stdin,
        via_file=value_file,
        prompt=f"value for secret {key!r}",
        label="value",
    )
    upsert_secret(
        cfg,
        key,
        value,
        session=session,
        admin=admin,
        hidden=not visible,
    )
    flag = "visible" if visible else "hidden"
    click.echo(f"  upserted secret {key!r} ({flag})")


@secret.command("show")
@click.argument("key")
def secret_show(key: str) -> None:
    """Show metadata for KEY (NOT the value)."""
    cfg = load_config()
    session, admin = _resolve_auth(cfg.name)
    meta = get_secret_meta(cfg, key, session=session, admin=admin)
    hidden = meta.get("is_hidden_value")
    click.echo(f"  key:        {meta.get('key')}")
    click.echo(f"  hidden:     {hidden}")
    click.echo(f"  visibility: {meta.get('visibility')}")
    if hidden:
        click.echo("  value:      <redacted -- hidden-value flag set>")
    else:
        click.echo("  value:      <not printed by dap-cli; use the orchestrator API directly if required>")


@secret.command("delete")
@click.argument("key")
def secret_delete(key: str) -> None:
    """Delete the secret KEY."""
    cfg = load_config()
    session, admin = _resolve_auth(cfg.name)
    delete_secret_api(cfg, key, session=session, admin=admin)
    click.echo(f"  deleted secret {key!r}")
