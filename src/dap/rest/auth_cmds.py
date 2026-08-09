"""Identity commands: ``auth whoami`` / ``auth can-i`` / ``auth roles``.

Registered onto the existing ``auth`` group alongside the legacy login /
mint-token helpers. Identity is read from the bearer's JWT claims; ``roles``
lists the platform's IAM roles from the portal.
"""

from __future__ import annotations

import click

from .auth import TokenProvider, decode_claims
from .config import resolve_binding
from .context import Invocation
from .output import render


def _bearer_claims(inv: Invocation) -> dict:
    # An explicit --token is self-contained: decode it directly without resolving
    # a context. Resolving first would require a configured context even when the
    # caller supplied a token (and broke `whoami`/`can-i` in a clean environment).
    if inv.token_override:
        return decode_claims(inv.token_override)
    binding = resolve_binding(inv.config, "portal", context_name=inv.context_name)
    token = TokenProvider(inv.config, inv.store).bearer(binding)
    return decode_claims(token)


def register(auth_group: click.Group) -> None:
    @auth_group.command("whoami")
    @click.pass_obj
    def whoami(inv: Invocation):
        """Show the current identity and roles from the bearer token."""
        claims = _bearer_claims(inv)
        sub_type = claims.get("sub_type", "user")
        lines = [
            f"Type:      {'Service Account' if sub_type == 'client' else 'User'}",
            f"Subject:   {claims.get('sub', '?')}",
            f"Name:      {claims.get('name', '?')}",
            f"Org ID:    {claims.get('org_id', '?')}",
            "Roles:",
            *(f" - {r}" for r in claims.get("roles", [])),
        ]
        click.echo("\n".join(lines))

    @auth_group.command("can-i")
    @click.option("--role", required=True, help="Role to check (case-insensitive).")
    @click.pass_obj
    def can_i(inv: Invocation, role: str):
        """Exit 0 and print 'yes' if the current identity has ROLE, else exit 1."""
        roles = [r.lower() for r in _bearer_claims(inv).get("roles", [])]
        if role.lower() in roles:
            click.echo("yes")
        else:
            click.echo("no")
            raise SystemExit(1)

    @auth_group.command("roles")
    @click.pass_obj
    def roles(inv: Invocation):
        """List IAM roles defined in the portal."""
        with inv.client_for("portal") as client:
            data = client.list_all("/rest/v1/iam/roles", list_key="results")
        click.echo(render(data, inv.output, no_headers=inv.no_headers))
