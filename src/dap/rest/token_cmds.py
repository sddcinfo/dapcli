"""``dap tokens api-token`` -- obtain a bearer via client-credentials.

Mirrors the reference CLI's token command: exchange the configured user's
client credentials for a bearer and print it, optionally persisting it to the
0600 credential store with ``--save``.
"""

from __future__ import annotations

import click

from ..errors import DapError
from .auth import mint_token
from .config import resolve_binding
from .context import Invocation
from .credentials import CredentialStore


@click.group(name="tokens")
def tokens() -> None:
    """Manage API tokens."""


@tokens.command("api-token")
@click.option("--save", is_flag=True, help="Persist the token to the credential store.")
@click.pass_obj
def api_token(inv: Invocation, save: bool):
    """Obtain a bearer token for the current context's portal user."""
    binding = resolve_binding(inv.config, "portal", context_name=inv.context_name)
    store = CredentialStore()
    secret = store.get(binding.user.name)
    if not (binding.user.client_id and secret.client_secret):
        raise DapError(
            f"user {binding.user.name!r} has no client credentials. "
            f"Set them with `dap config set-credentials {binding.user.name} --client-id <id> --client-secret <s>`."
        )
    minted = mint_token(
        binding.cluster.server,
        client_id=binding.user.client_id,
        client_secret=secret.client_secret,
        tenant_id=binding.user.tenant_id,
        grant_type=binding.user.grant_type,
        insecure=inv.insecure or binding.cluster.insecure_skip_tls_verify,
    )
    if save:
        store.set(binding.user.name, token=minted.raw)
        click.echo(f"token saved for user {binding.user.name!r}")
    else:
        click.echo(minted.raw)
