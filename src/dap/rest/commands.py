"""Builds the generic ``portal`` and ``orchestrator`` command groups.

Every component exposes the same verb set over the resource registry, so the
verbs are defined once and attached to each component group. This is what makes
``dap`` a drop-in for the reference CLI's ``<component> <verb> <type>`` grammar.
"""

from __future__ import annotations

import click

from .verbs import audit, lifecycle, meta, observe, read, write


def _local_output(func):
    """Accept -o/--no-headers after the verb too (drop-in ergonomics)."""
    func = click.option("--no-headers", "no_headers_", is_flag=True, default=False)(func)
    func = click.option("-o", "--output", "output_", default=None)(func)
    return func


def _apply(inv, output_, no_headers_) -> None:
    if output_:
        inv.output = output_
    if no_headers_:
        inv.no_headers = True


def _add_read_verbs(group: click.Group, component: str) -> None:
    @group.command("get")
    @click.argument("resource")
    @click.argument("name", required=False)
    @_local_output
    @click.pass_obj
    def _get(inv, resource, name, output_, no_headers_):
        """List a resource type, or get one by NAME."""
        _apply(inv, output_, no_headers_)
        click.echo(read.get(inv, component, resource, name))

    @group.command("describe")
    @click.argument("resource")
    @click.argument("name")
    @click.pass_obj
    def _describe(inv, resource, name):
        """Full structured dump of one resource."""
        click.echo(read.describe(inv, component, resource, name))

    @group.command("explain")
    @click.argument("resource")
    @click.pass_obj
    def _explain(inv, resource):
        """Show a resource type's kind, endpoint, and verbs."""
        click.echo(read.explain(inv, component, resource))

    @group.command("api-resources")
    @_local_output
    @click.pass_obj
    def _api_resources(inv, output_, no_headers_):
        """List the resource types this component supports."""
        _apply(inv, output_, no_headers_)
        click.echo(read.api_resources(inv, component, wide=(inv.output == "wide")))


def _add_write_verbs(group: click.Group, component: str) -> None:
    @group.command("create")
    @click.argument("resource")
    @click.option("-f", "--filename", default=None, help="JSON/YAML manifest (multi-doc allowed).")
    @click.option("--set", "set_pairs", multiple=True, help="Imperative key=value field.")
    @click.pass_obj
    def _create(inv, resource, filename, set_pairs):
        """Create a resource from a manifest or --set fields."""
        click.echo(write.create(inv, component, resource, filename=filename, set_pairs=set_pairs))

    @group.command("apply")
    @click.argument("resource")
    @click.option("-f", "--filename", required=True, help="JSON/YAML manifest (multi-doc allowed).")
    @click.pass_obj
    def _apply(inv, resource, filename):
        """Patch-or-create a resource from a manifest."""
        click.echo(write.apply(inv, component, resource, filename=filename))

    @group.command("patch")
    @click.argument("resource")
    @click.argument("name")
    @click.option("--set", "set_pairs", multiple=True, help="Imperative key=value field.")
    @click.pass_obj
    def _patch(inv, resource, name, set_pairs):
        """Update fields of one resource."""
        click.echo(write.patch(inv, component, resource, name, set_pairs=set_pairs))

    @group.command("delete")
    @click.argument("resource")
    @click.argument("names", nargs=-1, required=True)
    @click.option("--force", is_flag=True, help="Skip confirmation.")
    @click.pass_obj
    def _delete(inv, resource, names, force):
        """Delete one or more resources by name."""
        click.echo(write.delete(inv, component, resource, names))


def _add_lifecycle_verbs(group: click.Group, component: str) -> None:
    @group.command("action")
    @click.argument("resource")
    @click.argument("name")
    @click.argument("action_name")
    @click.option("--set", "set_pairs", multiple=True, help="Action params as key=value.")
    @click.pass_obj
    def _action(inv, resource, name, action_name, set_pairs):
        """Invoke a named sub-operation on a resource."""
        click.echo(lifecycle.action(inv, component, resource, name, action_name, set_pairs=set_pairs))

    @group.command("wait")
    @click.argument("resource")
    @click.argument("name")
    @click.option("--for", "condition", required=True, help="e.g. condition=Ready (matches a status field).")
    @click.option("--timeout", default=30.0)
    @click.pass_obj
    def _wait(inv, resource, name, condition, timeout):
        """Poll until a resource reaches a status condition."""
        click.echo(lifecycle.wait(inv, component, resource, name, condition=condition, timeout=timeout))

    @group.command("diff")
    @click.argument("resource")
    @click.option("-f", "--filename", required=True)
    @click.pass_obj
    def _diff(inv, resource, filename):
        """Diff a local manifest against the live resource."""
        click.echo(lifecycle.diff(inv, component, resource, filename=filename))

    @group.command("edit")
    @click.argument("resource")
    @click.argument("name")
    @click.pass_obj
    def _edit(inv, resource, name):
        """Edit a resource in $EDITOR and apply the change."""
        click.echo(lifecycle.edit(inv, component, resource, name))


def _add_observe_verbs(group: click.Group, component: str) -> None:
    @group.command("logs")
    @click.argument("resource")
    @click.argument("name")
    @click.option("--tail", type=int, default=None)
    @_local_output
    @click.pass_obj
    def _logs(inv, resource, name, tail, output_, no_headers_):
        """Print a resource's logs."""
        _apply(inv, output_, no_headers_)
        click.echo(observe.logs(inv, component, resource, name, tail=tail))

    @group.command("events")
    @click.argument("resource")
    @click.argument("name")
    @click.option("--tail", type=int, default=None)
    @_local_output
    @click.pass_obj
    def _events(inv, resource, name, tail, output_, no_headers_):
        """Print a resource's events."""
        _apply(inv, output_, no_headers_)
        click.echo(observe.events(inv, component, resource, name, tail=tail))


def _add_meta_verbs(group: click.Group, component: str) -> None:
    @group.command("tag")
    @click.argument("resource")
    @click.argument("name")
    @click.argument("pairs", nargs=-1, required=True)
    @click.pass_obj
    def _tag(inv, resource, name, pairs):
        """Add key=value tags to a resource."""
        click.echo(meta.tag(inv, component, resource, name, pairs))

    @group.command("untag")
    @click.argument("resource")
    @click.argument("name")
    @click.argument("keys", nargs=-1, required=True)
    @click.pass_obj
    def _untag(inv, resource, name, keys):
        """Remove tags from a resource by key."""
        click.echo(meta.untag(inv, component, resource, name, keys))

    @group.command("search")
    @click.argument("query")
    @_local_output
    @click.pass_obj
    def _search(inv, query, output_, no_headers_):
        """Global full-text search across this component."""
        _apply(inv, output_, no_headers_)
        click.echo(meta.search(inv, component, query))


def build_component_group(name: str, component: str) -> click.Group:
    @click.group(name=name, help=f"{component} resources (full verb set).")
    def grp():
        pass

    _add_read_verbs(grp, component)
    _add_write_verbs(grp, component)
    _add_lifecycle_verbs(grp, component)
    _add_observe_verbs(grp, component)
    _add_meta_verbs(grp, component)
    _add_audit_verbs(grp, component)
    return grp


def _add_audit_verbs(group: click.Group, component: str) -> None:
    @group.command("alerts")
    @click.option("--severity", default=None)
    @click.option("--from", "since", default=None)
    @click.option("--limit", type=int, default=None)
    @_local_output
    @click.pass_obj
    def _alerts(inv, severity, since, limit, output_, no_headers_):
        """Query alerts (portal GET / orchestrator POST)."""
        _apply(inv, output_, no_headers_)
        click.echo(audit.alerts(inv, component, severity=severity, since=since, limit=limit))

    @group.command("audit-logs")
    @click.option("--username", default=None)
    @click.option("--operation", default=None)
    @click.option("--limit", type=int, default=None)
    @_local_output
    @click.pass_obj
    def _audit_logs(inv, username, operation, limit, output_, no_headers_):
        """Query audit logs (portal GET / orchestrator POST)."""
        _apply(inv, output_, no_headers_)
        click.echo(audit.audit_logs(inv, component, username=username, operation=operation, limit=limit))


def build_portal_group() -> click.Group:
    from .subtrees import build_so_group

    grp = build_component_group("portal", "portal")
    grp.add_command(build_so_group())
    return grp


def build_orchestrator_group() -> click.Group:
    from .subtrees import build_cluster_group, build_drift_group, build_vm_group

    @click.group(name="orchestrator")
    def orchestrator():
        """Manage DAP Orchestrator resources (neo / dpc / ai outcomes)."""

    for outcome in ("neo", "dpc", "ai"):
        outcome_grp = build_component_group(outcome, outcome)
        outcome_grp.add_command(build_drift_group())
        outcome_grp.add_command(build_vm_group())
        outcome_grp.add_command(build_cluster_group())
        orchestrator.add_command(outcome_grp)
    return orchestrator
