"""kubectl-style ``dap config`` subcommands for the contexts store.

Registered onto the existing ``config`` group so the legacy ``config init`` /
``config show`` keep working alongside ``set-cluster`` / ``set-context`` / etc.
Secrets (token, client-secret) go to the 0600 credential store; everything else
to the non-secret contexts store.
"""

from __future__ import annotations

import click

from ..errors import DapError
from .config import Cluster, Context, User, load_config, save_config
from .credentials import CredentialStore


def _redact(value: str | None) -> str:
    if not value:
        return ""
    return ("*" * max(0, len(value) - 4)) + value[-4:]


def register(config_group: click.Group) -> None:
    @config_group.command("set-cluster")
    @click.argument("name")
    @click.option("--server", required=True)
    @click.option("--insecure-skip-tls-verify", "insecure", is_flag=True)
    @click.option("--certificate-authority", "ca_bundle", default=None)
    @click.option("--proxy-url", default=None)
    def set_cluster(name, server, insecure, ca_bundle, proxy_url):
        """Create or update a cluster (server + TLS)."""
        cfg = load_config()
        cfg.upsert_cluster(
            Cluster(
                name=name, server=server, insecure_skip_tls_verify=insecure, ca_bundle=ca_bundle, proxy_url=proxy_url
            )
        )
        save_config(cfg)
        click.echo(f'Cluster "{name}" set.')

    @config_group.command("set-credentials")
    @click.argument("name")
    @click.option("--client-id", default=None)
    @click.option("--org-id", "--tenant-id", "tenant_id", default=None)
    @click.option("--grant-type", default="client_credentials")
    @click.option("--client-secret", default=None, help="If omitted with --client-id, prompts hidden.")
    @click.option("--token", default=None, help="Persist a raw bearer token.")
    def set_credentials(name, client_id, tenant_id, grant_type, client_secret, token):
        """Create or update a user; secrets go to the 0600 store."""
        cfg = load_config()
        existing = cfg.user(name)
        cfg.upsert_user(
            User(
                name=name,
                client_id=client_id or (existing.client_id if existing else None),
                tenant_id=tenant_id or (existing.tenant_id if existing else None),
                grant_type=grant_type,
            )
        )
        save_config(cfg)
        store = CredentialStore()
        if client_id and client_secret is None and token is None:
            client_secret = click.prompt(f"client secret for {name}", hide_input=True)
        if client_secret is not None:
            store.set(name, client_secret=client_secret)
        if token is not None:
            store.set(name, token=token)
        click.echo(f'User "{name}" set.')

    @config_group.command("set-context")
    @click.argument("name")
    @click.option("--portal-cluster", default=None)
    @click.option("--portal-user", default=None)
    @click.option("--orchestrator-cluster", default=None)
    @click.option("--orchestrator-user", default=None)
    @click.option("--cluster", default=None, help="Shorthand: bind both planes to one cluster.")
    @click.option("--user", default=None, help="Shorthand: bind both planes to one user.")
    @click.option("--outcome", default="neo", type=click.Choice(["neo", "dpc", "ai"]))
    @click.option("--namespace", default=None)
    @click.option("--use", is_flag=True, help="Switch to this context after creating it.")
    def set_context(
        name,
        portal_cluster,
        portal_user,
        orchestrator_cluster,
        orchestrator_user,
        cluster,
        user,
        outcome,
        namespace,
        use,
    ):
        """Create or update a context (bind portal + orchestrator)."""
        cfg = load_config()
        cfg.upsert_context(
            Context(
                name=name,
                portal_cluster=portal_cluster or cluster,
                portal_user=portal_user or user,
                orchestrator_cluster=orchestrator_cluster or cluster,
                orchestrator_user=orchestrator_user or user,
                outcome=outcome,
                namespace=namespace,
            )
        )
        if use:
            cfg.current_context = name
        save_config(cfg)
        click.echo(f'Context "{name}" set.' + (" (current)" if use else ""))

    @config_group.command("use-context")
    @click.argument("name")
    def use_context(name):
        """Set the current context."""
        cfg = load_config()
        if cfg.context(name) is None:
            raise DapError(f"no context named {name!r}.")
        cfg.current_context = name
        save_config(cfg)
        click.echo(f'Switched to context "{name}".')

    @config_group.command("current-context")
    def current_context():
        """Print the current context name."""
        click.echo(load_config().current_context or "(none)")

    @config_group.command("rename-context")
    @click.argument("old")
    @click.argument("new")
    def rename_context(old, new):
        """Rename a context."""
        cfg = load_config()
        ctx = cfg.context(old)
        if ctx is None:
            raise DapError(f"no context named {old!r}.")
        cfg.contexts = [c for c in cfg.contexts if c.name != old]
        cfg.upsert_context(Context(**{**ctx.__dict__, "name": new}))
        if cfg.current_context == old:
            cfg.current_context = new
        save_config(cfg)
        click.echo(f'Renamed context "{old}" -> "{new}".')

    for kind in ("clusters", "users", "contexts"):

        @config_group.command(f"get-{kind}")
        @click.pass_obj
        def _get(inv, _kind=kind):
            """List configured entries."""
            cfg = load_config()
            items = getattr(cfg, _kind)
            for item in items:
                marker = "*" if (_kind == "contexts" and item.name == cfg.current_context) else " "
                click.echo(f"{marker} {item.name}")

    for kind, attr in (("cluster", "clusters"), ("user", "users"), ("context", "contexts")):

        @config_group.command(f"delete-{kind}")
        @click.argument("name")
        def _delete(name, _attr=attr):
            """Delete a config entry by name."""
            cfg = load_config()
            setattr(cfg, _attr, [x for x in getattr(cfg, _attr) if x.name != name])
            save_config(cfg)
            click.echo(f"deleted {name}")

    @config_group.command("view")
    def view():
        """Print the contexts store with secrets redacted."""
        cfg = load_config()
        store = CredentialStore()
        click.echo(f"current-context: {cfg.current_context or '(none)'}")
        click.echo("clusters:")
        for c in cfg.clusters:
            click.echo(f"  - {c.name}: {c.server} (insecure={c.insecure_skip_tls_verify})")
        click.echo("users:")
        for u in cfg.users:
            secret = store.get(u.name)
            click.echo(
                f"  - {u.name}: client_id={u.client_id} secret={_redact(secret.client_secret)} token={_redact(secret.token)}"
            )
        click.echo("contexts:")
        for ctx in cfg.contexts:
            click.echo(
                f"  - {ctx.name}: portal={ctx.portal_cluster}/{ctx.portal_user} orch={ctx.orchestrator_cluster}/{ctx.orchestrator_user} outcome={ctx.outcome}"
            )

    @config_group.command("validate")
    def validate():
        """Check the contexts store for common problems."""
        cfg = load_config()
        problems: list[str] = []
        names = {c.name for c in cfg.clusters}
        users = {u.name for u in cfg.users}
        for ctx in cfg.contexts:
            for label, cl, us in (
                ("portal", ctx.portal_cluster, ctx.portal_user),
                ("orchestrator", ctx.orchestrator_cluster, ctx.orchestrator_user),
            ):
                if cl and cl not in names:
                    problems.append(f"context {ctx.name}: {label} cluster {cl!r} does not exist")
                if us and us not in users:
                    problems.append(f"context {ctx.name}: {label} user {us!r} does not exist")
        if cfg.current_context and cfg.context(cfg.current_context) is None:
            problems.append(f"current-context {cfg.current_context!r} does not exist")
        if problems:
            for p in problems:
                click.echo(f"ERROR: {p}")
            raise DapError(f"{len(problems)} config problem(s) found.")
        click.echo("config OK")
