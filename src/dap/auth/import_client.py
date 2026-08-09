"""``dap auth import-client-credentials``.

Most installs do not need the SQL-fallback bootstrap. If the
operator already has a customer-org admin client (provisioned via
the portal admin UI or another tool), this command writes those
credentials where dap-cli expects them, with the same persistence
shape that ``bootstrap-service-account`` produces.

The client_secret value is accepted through one of three channels,
ranked by safety. Argv and environment variables are NOT accepted:

1. **Interactive prompt (default, when stdin is a TTY).** Read via
   ``hide_input=True`` so the value never lands in shell history,
   argv, env, or any captured log.
2. ``--client-secret-stdin`` -- pipe the value into stdin. Suitable
   for scripts.
3. ``--client-secret-file PATH`` -- read the value from a file
   (whitespace trimmed).

The output JSON is written via an atomic ``O_CREAT|O_EXCL|0o600``
open-and-rename so it is owner-only-readable from inception. A
straight ``write_text`` + ``chmod`` leaves a microsecond window
where the file is world-readable under the default umask.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import click

from ..bootstrap import BootstrapResult
from ..config import load_config
from ..secret_input import read_secret


def _api_client_path() -> Path:
    return Path.home() / ".config" / "dap-cli" / "api-client.json"


def _atomic_write(path: Path, payload: str) -> None:
    """O_CREAT|O_EXCL|O_TRUNC + 0o600 + rename. Never world-readable."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(payload)
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        finally:
            raise


def register(auth_group: click.Group) -> None:
    """Register ``dap auth import-client-credentials`` on the auth group."""

    @auth_group.command("import-client-credentials")
    @click.option("--client-id", required=True, help="UUID of the iam-mgmt-svc client row.")
    @click.option(
        "--client-secret-stdin",
        is_flag=True,
        default=False,
        help="Read client_secret from stdin (for scripts; never appears in argv).",
    )
    @click.option(
        "--client-secret-file",
        type=click.Path(dir_okay=False),
        default=None,
        help="Read client_secret from a file (whitespace trimmed).",
    )
    @click.option(
        "--org-id",
        "org_id",
        default=None,
        help="Customer org UUID. Defaults to the realm in the active config (which usually matches).",
    )
    @click.option(
        "--role-name",
        default="Administrator",
        show_default=True,
        help="Informational label only; the role binding lives in iam-mgmt-svc, not in this file.",
    )
    def import_client_credentials(
        client_id: str,
        client_secret_stdin: bool,
        client_secret_file: str | None,
        org_id: str | None,
        role_name: str,
    ) -> None:
        """Persist an existing admin client without running the SQL bootstrap.

        Default behaviour prompts for the client_secret with input
        hidden (like `ssh-add` or `sudo`). For scripted runs, pipe
        via stdin or point at a file. The secret is NEVER accepted
        on the command line or through environment variables.

        Writes the same ``~/.config/dap-cli/api-client.json`` shape
        that ``bootstrap-service-account`` produces, so the inventory,
        blueprint, and secret subcommands pick it up via the standard
        auth resolver.
        """
        cfg = load_config()
        secret = read_secret(
            via_stdin=client_secret_stdin,
            via_file=client_secret_file,
            prompt="client_secret",
            label="client-secret",
        )
        result = BootstrapResult(
            client_id=client_id,
            client_secret=secret,
            role_id="",
            role_name=role_name,
            cluster=cfg.name,
        )
        # Ignore org_id for the on-disk record; the cluster's config
        # already carries it, and mint_onprem_token reads it from
        # config. Still surface a mismatch warning if the operator
        # passed an explicit value that disagrees.
        if org_id and org_id != cfg.org_id:
            click.echo(
                f"  warning: --org-id {org_id} differs from active cluster org_id {cfg.org_id}. The active config wins."
            )
        path = _api_client_path()
        _atomic_write(
            path,
            json.dumps(
                {
                    "cluster": result.cluster,
                    "client_id": result.client_id,
                    "client_secret": result.client_secret,
                    "role_id": result.role_id,
                    "role_name": result.role_name,
                },
                indent=2,
            )
            + "\n",
        )
        click.echo(f"  imported client {client_id} for cluster {cfg.name} -> {path}")
