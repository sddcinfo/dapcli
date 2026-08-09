"""``dap auth bootstrap-service-account`` subcommand.

Two secrets feed into this flow: the template client's plaintext
password (the existing iam-mgmt-svc row whose hash gets cloned) and
the dapp postgres superuser password. Both are read via the shared
:func:`dap.secret_input.read_secret` helper, so they reach the CLI
through the same channels every other secret in the tree uses:

* interactive hidden prompt (default, when stdin is a TTY)
* ``--<name>-stdin`` (script)
* ``--<name>-file PATH`` (managed file)

Argv and environment variables are explicitly NOT accepted.
"""

from __future__ import annotations

import click

from ..auth.commands import auth as _auth_group
from ..config import load_config
from ..secret_input import read_secret
from .service_account import persist, provision_admin_client


@_auth_group.command("bootstrap-service-account")
@click.option(
    "--template-client-id",
    required=True,
    help="UUID of an existing iam-mgmt-svc client whose (secret, salt) "
    "hash will be cloned. The caller must know this client's "
    "plaintext password.",
)
@click.option(
    "--template-plaintext-stdin",
    is_flag=True,
    default=False,
    help="Read the template client's plaintext password from stdin.",
)
@click.option(
    "--template-plaintext-file",
    type=click.Path(dir_okay=False),
    default=None,
    help="Read the template client's plaintext password from a file.",
)
@click.option(
    "--pg-password-stdin",
    is_flag=True,
    default=False,
    help="Read the postgres superuser password from stdin.",
)
@click.option(
    "--pg-password-file",
    type=click.Path(dir_okay=False),
    default=None,
    help="Read the postgres superuser password from a file.",
)
@click.option("--role-name", default="Administrator", show_default=True, help="Realm role to grant the new client.")
@click.option(
    "--client-name", default="dap-cli-automation", show_default=True, help="Friendly name for the new client."
)
@click.option("--client-id", default=None, help="Explicit UUID override (otherwise derived deterministically).")
@click.option("--role-id", default=None, help="Explicit role UUID override.")
def bootstrap(
    template_client_id: str,
    template_plaintext_stdin: bool,
    template_plaintext_file: str | None,
    pg_password_stdin: bool,
    pg_password_file: str | None,
    role_name: str,
    client_name: str,
    client_id: str | None,
    role_id: str | None,
) -> None:
    """Provision an admin-roled API service account.

    This is a temporary workaround for DAP 2.0.0.1. Once the upstream
    portal OIDC code-flow callback is fixed, the service account can
    instead be created via the portal UI and pulled in with
    ``dap auth import-client-credentials``.

    Both required secrets (template client plaintext, postgres
    superuser password) are read via interactive hidden prompts by
    default. Pipe via stdin or point at a file for scripted runs.
    Neither secret is accepted on argv or via env vars.
    """
    cfg = load_config()
    plaintext = read_secret(
        via_stdin=template_plaintext_stdin,
        via_file=template_plaintext_file,
        prompt="template client plaintext password",
        label="template-plaintext",
    )
    pg_pwd = read_secret(
        via_stdin=pg_password_stdin,
        via_file=pg_password_file,
        prompt="dapp postgres superuser password",
        label="pg-password",
    )
    result = provision_admin_client(
        cfg,
        template_client_id=template_client_id,
        template_plaintext=plaintext,
        pg_password=pg_pwd,
        role_name=role_name,
        client_name=client_name,
        client_id_override=client_id,
        role_id_override=role_id,
    )
    written = persist(result)
    click.echo(f"  provisioned client {result.client_id} (role={result.role_name})")
    click.echo(f"  credentials saved -> {written}")
