"""``dap plugin`` subcommand surface."""

from __future__ import annotations

import os
from pathlib import Path

import click

from ..auth.session import load_session
from ..bootstrap import load_persisted
from ..config import load_config
from ..errors import DapError
from .client import (
    DEFAULT_BUILD_IMAGE,
    DEFAULT_PLATFORM,
    DEFAULT_PYTHON_VERSION,
    build_wagon,
    delete_plugin,
    list_plugins,
    upload_plugin,
    wait_plugin_uploaded,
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


@click.group("plugin")
def plugin() -> None:
    """Build, upload, list, and delete orchestrator plugins (.wgn)."""


@plugin.command("upload")
@click.argument("wagon", type=click.Path(exists=True, dir_okay=False))
@click.option("--visibility", default="tenant", show_default=True, type=click.Choice(["private", "tenant", "global"]))
@click.option("--insecure/--secure", default=True, help="Skip TLS verification on the orchestrator endpoint.")
@click.option("--no-wait", is_flag=True, help="Return as soon as POST completes; don't poll for state=uploaded.")
def plugin_upload(wagon: str, visibility: str, insecure: bool, no_wait: bool) -> None:
    """Upload a wagon (.wgn) to the orchestrator."""
    cfg = load_config()
    session, admin = _resolve_auth(cfg.name)
    wagon_path = Path(wagon).resolve()
    click.echo(f"uploading {wagon_path.name} -> {cfg.orchestrator_url}/api/v3.1/plugins")
    body = upload_plugin(
        cfg,
        wagon_path,
        visibility=visibility,
        session=session,
        admin=admin,
        insecure=insecure,
    )
    plugin_id = body.get("id")
    if not plugin_id:
        raise DapError(f"upload returned no plugin id: {body}")
    click.echo(
        f"uploaded: id={plugin_id} "
        f"package_name={body.get('package_name')} "
        f"version={body.get('package_version')} "
        f"state={body.get('state')}"
    )
    if not no_wait:
        final = wait_plugin_uploaded(cfg, plugin_id, session=session, admin=admin, insecure=insecure)
        click.echo(f"state=uploaded archive_name={final.get('archive_name')}")


@plugin.command("list")
@click.option("--limit", default=100, show_default=True)
@click.option("--insecure/--secure", default=True)
def plugin_list(limit: int, insecure: bool) -> None:
    """List installed plugins."""
    cfg = load_config()
    session, admin = _resolve_auth(cfg.name)
    items = list_plugins(cfg, size=limit, session=session, admin=admin, insecure=insecure)
    if not items:
        click.echo("(no plugins installed)")
        return
    for item in items:
        click.echo(f"{item.get('package_name')} {item.get('package_version')} [{item.get('state')}]")
        click.echo(
            f"  id={item.get('id')} distribution={item.get('distribution')} platform={item.get('supported_platform')}"
        )


@plugin.command("delete")
@click.argument("plugin_id")
@click.option("--force", is_flag=True, help="Delete even if a deployment references this plugin.")
@click.option("--insecure/--secure", default=True)
def plugin_delete(plugin_id: str, force: bool, insecure: bool) -> None:
    """Delete a plugin by id. 404 is treated as success."""
    cfg = load_config()
    session, admin = _resolve_auth(cfg.name)
    delete_plugin(cfg, plugin_id, force=force, session=session, admin=admin, insecure=insecure)
    click.echo(f"deleted plugin {plugin_id}")


@plugin.command("build")
@click.argument("source_dir", type=click.Path(exists=True, file_okay=False, resolve_path=True))
@click.option(
    "--output-dir",
    "output_dir",
    type=click.Path(file_okay=False, resolve_path=True),
    default=None,
    help="Where to write the built wagon (default: <source_dir>/dist).",
)
@click.option(
    "--container",
    default=None,
    help=f"Build image (default: {DEFAULT_BUILD_IMAGE}; env DAP_PLUGIN_BUILD_IMAGE overrides).",
)
@click.option("--python-version", default=None, help=f"cpython ABI tag (default: {DEFAULT_PYTHON_VERSION}).")
@click.option("--platform", "platform", default=None, help=f"Wagon platform tag (default: {DEFAULT_PLATFORM}).")
@click.option("--runtime", default="docker", show_default=True, type=click.Choice(["docker", "podman"]))
@click.option("--timeout", default=1200, show_default=True, help="Build timeout (seconds).")
def plugin_build(
    source_dir: str,
    output_dir: str | None,
    container: str | None,
    python_version: str | None,
    platform: str | None,
    runtime: str,
    timeout: int,
) -> None:
    """Build a wagon (.wgn) for a plugin source dir inside a manylinux container.

    The container matches the DAP mgmtworker's Python ABI by default. On a
    non-x86_64 host, register QEMU binfmt first:

        docker run --privileged --rm tonistiigi/binfmt --install amd64
    """
    src = Path(source_dir)
    dst = Path(output_dir) if output_dir else src / "dist"
    image = container or os.environ.get("DAP_PLUGIN_BUILD_IMAGE", DEFAULT_BUILD_IMAGE)
    py = python_version or os.environ.get("DAP_PLUGIN_BUILD_PYTHON", DEFAULT_PYTHON_VERSION)
    plat = platform or os.environ.get("DAP_PLUGIN_BUILD_PLATFORM", DEFAULT_PLATFORM)
    click.echo(f"building wagon from {src} (image={image}, py={py}, platform={plat}) ...")
    wagon = build_wagon(
        src,
        dst,
        container=image,
        python_version=py,
        platform=plat,
        runtime=runtime,
        timeout=float(timeout),
    )
    click.echo(f"wagon built: {wagon} ({wagon.stat().st_size:,} bytes)")
    click.echo(f"upload with: dap plugin upload {wagon}")
