"""Top-level Click group registration.

Each sub-package contributes its own commands via a ``commands`` module.
This file is intentionally small: any new feature should add a new
sub-package and have its commands registered here in one line.
"""

from __future__ import annotations

import sys

import click

from . import __version__
from .auth.commands import auth
from .auth.import_client import register as _register_import_client
from .blueprint.commands import blueprint
from .bootstrap import commands as _bootstrap_commands  # noqa: F401  -- side-effects on `auth`
from .config.commands import config
from .deployment.commands import deployment
from .errors import DapError
from .inventory.commands import inventory
from .plugin.commands import plugin
from .rest.auth_cmds import register as _register_rest_auth
from .rest.commands import build_orchestrator_group, build_portal_group
from .rest.config_cmds import register as _register_rest_config
from .rest.context import Invocation
from .rest.extension import ExtensibleGroup, extension
from .rest.token_cmds import tokens
from .secrets.commands import secret

_register_import_client(auth)
_register_rest_config(config)
_register_rest_auth(auth)


@click.group(cls=ExtensibleGroup, help="Headless CLI for the Dell Automation Platform.")
@click.version_option(__version__)
@click.option("-o", "--output", default="table", help="table|json|yaml|wide|name|manifest")
@click.option("--no-headers", is_flag=True, help="Strip table headers.")
@click.option("--context", "context_name", default=None, help="Config context to use for this call.")
@click.option("-n", "--namespace", default=None, help="Namespace scope for this call.")
@click.option("--curl", is_flag=True, help="Print the equivalent curl instead of executing.")
@click.option(
    "--dry-run",
    is_flag=False,
    flag_value="client",
    default="none",
    help="none|client|api (mutations only). Bare --dry-run means client.",
)
@click.option("--include-token", is_flag=True, help="Show the real token in --curl/--dry-run output.")
@click.option("--insecure-skip-tls-verify", "insecure", is_flag=True, help="Skip TLS verification.")
@click.option("--server", default=None, help="Override the component server URL.")
@click.option("--token", default=None, help="Override the bearer token.")
@click.pass_context
def cli(
    ctx, output, no_headers, context_name, namespace, curl, dry_run, include_token, insecure, server, token
) -> None:
    """Entry point registered as the ``dap`` console script."""
    ctx.obj = Invocation.build(
        output=output,
        no_headers=no_headers,
        context_name=context_name,
        namespace=namespace,
        curl=curl,
        dry_run=dry_run,
        include_token=include_token,
        insecure=insecure,
        server_override=server,
        token_override=token,
    )


cli.add_command(config)
cli.add_command(auth)
cli.add_command(inventory)
cli.add_command(blueprint)
cli.add_command(deployment)
cli.add_command(plugin)
cli.add_command(secret)
cli.add_command(build_portal_group())
cli.add_command(build_orchestrator_group())
cli.add_command(tokens)
cli.add_command(extension)


@cli.command("version")
def version_cmd() -> None:
    """Print the client version."""
    click.echo(f"Client Version: {__version__}")


@cli.command("completion")
@click.argument("shell", type=click.Choice(["bash", "zsh", "fish"]))
def completion_cmd(shell: str) -> None:
    """Generate a shell completion script (bash|zsh|fish)."""
    from click.shell_completion import get_completion_class

    comp_cls = get_completion_class(shell)
    comp = comp_cls(cli, {}, "dap", "_DAP_COMPLETE")
    click.echo(comp.source())


def main() -> int:
    try:
        return cli.main(standalone_mode=False) or 0
    except DapError as e:
        e.show()
        return 1


if __name__ == "__main__":
    sys.exit(main())
