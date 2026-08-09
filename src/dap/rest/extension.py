"""kubectl-style extension mechanism.

An unknown subcommand ``dap foo ...`` is resolved to an executable named
``dap-foo`` on ``$PATH`` and exec'd with the remaining argv passed through
verbatim; the child's exit code and stdio are preserved. This is how
third-party plugins extend the CLI.
"""

from __future__ import annotations

import os
import shutil

import click

_PREFIX = "dap-"


def find_extension(name: str, which=shutil.which) -> str | None:
    return which(_PREFIX + name)


def discover_extensions(path_env: str | None = None) -> list[tuple[str, str]]:
    """Return (command-name, executable-path) for every dap-* on PATH."""
    seen: dict[str, str] = {}
    for directory in (path_env or os.environ.get("PATH", "")).split(os.pathsep):
        if not directory or not os.path.isdir(directory):
            continue
        for entry in sorted(os.listdir(directory)):
            if entry.startswith(_PREFIX):
                name = entry[len(_PREFIX) :]
                full = os.path.join(directory, entry)
                if name not in seen and os.access(full, os.X_OK):
                    seen[name] = full
    return sorted(seen.items())


class ExtensibleGroup(click.Group):
    """A Click group that falls back to ``dap-*`` plugins for unknown commands."""

    def get_command(self, ctx: click.Context, name: str):
        builtin = super().get_command(ctx, name)
        if builtin is not None:
            return builtin
        executable = find_extension(name)
        if executable is None:
            return None

        @click.command(
            name=name,
            context_settings={"ignore_unknown_options": True, "allow_extra_args": True, "help_option_names": []},
            add_help_option=False,
        )
        @click.argument("args", nargs=-1, type=click.UNPROCESSED)
        def _exec_extension(args):
            os.execvp(executable, [executable, *args])

        return _exec_extension


@click.group(name="extension")
def extension() -> None:
    """Manage dap CLI extensions."""


@extension.command("list")
def list_extensions():
    """List dap-* executables discovered on PATH."""
    found = discover_extensions()
    if not found:
        click.echo("no extensions found on PATH")
        return
    for name, path in found:
        click.echo(f"{name}\t{path}")
