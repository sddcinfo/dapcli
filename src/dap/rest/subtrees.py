"""Domain-specific sub-command trees: drift, so, vm, cluster.

These mirror the reference CLI's nested groups for operations that do not fit
the generic verb grammar. Endpoint shapes follow the platform's documented
``/rest/v1`` layout; the ``--curl``/``--dry-run`` flags let an operator preview
any call before it executes.
"""

from __future__ import annotations

import click

from .context import Invocation
from .output import render


def _emit(inv: Invocation, data) -> None:
    if data is None:
        return
    click.echo(render(data, inv.output, no_headers=inv.no_headers))


def build_drift_group() -> click.Group:
    @click.group(name="drift")
    def drift():
        """Deployment drift detection and remediation."""

    @drift.command("actual")
    @click.argument("deployment_id")
    @click.option("--limit", type=int, default=None)
    @click.pass_obj
    def actual(inv, deployment_id, limit):
        """Show detected drift for a deployment."""
        with inv.client_for("neo") as client:
            params = {"limit": str(limit)} if limit else None
            _emit(
                inv, client.list_all(f"/rest/v1/deployments/{deployment_id}/drift", list_key="results", params=params)
            )

    @drift.command("metrics")
    @click.argument("deployment_id")
    @click.pass_obj
    def metrics(inv, deployment_id):
        """Per-category drift counts for a deployment."""
        with inv.client_for("neo") as client:
            _emit(inv, client.get_json(f"/rest/v1/deployments/{deployment_id}/drift/metrics"))

    @drift.command("remediate")
    @click.argument("deployment_id")
    @click.option("--mode", type=click.Choice(["override", "update"]), required=True)
    @click.pass_obj
    def remediate(inv, deployment_id, mode):
        """Remediate drift (override = revert, update = accept)."""
        with inv.client_for("neo") as client:
            resp = client.request(
                "POST", f"/rest/v1/deployments/{deployment_id}/drift/remediate", json_body={"resolution_mode": mode}
            )
        if resp is not None:
            click.echo(f"deployment {deployment_id}: remediation ({mode}) started")

    return drift


def _so_subresource(name: str, path: str):
    @click.group(name=name)
    def grp():
        pass

    @grp.command("list")
    @click.pass_obj
    def _list(inv):
        """List entries."""
        with inv.client_for("portal") as client:
            _emit(inv, client.list_all(f"/rest/v1/service-orchestration/{path}", list_key="items"))

    @grp.command("get")
    @click.argument("ident")
    @click.pass_obj
    def _get(inv, ident):
        """Get one entry by id."""
        with inv.client_for("portal") as client:
            _emit(inv, client.get_json(f"/rest/v1/service-orchestration/{path}/{ident}"))

    return grp


def build_so_group() -> click.Group:
    @click.group(name="so")
    def so():
        """Service-orchestration (Cloudify Manager) passthrough."""

    for name, path in (
        ("nodes", "nodes"),
        ("node-instances", "node-instances"),
        ("executions", "executions"),
        ("deploy-groups", "deployment-groups"),
        ("exec-groups", "execution-groups"),
    ):
        so.add_command(_so_subresource(name, path))

    @so.command("version")
    @click.pass_obj
    def version(inv):
        """Cloudify Manager version."""
        with inv.client_for("portal") as client:
            _emit(inv, client.get_json("/rest/v1/service-orchestration/version"))

    return so


def build_vm_group() -> click.Group:
    @click.group(name="vm")
    def vm():
        """Virtual-machine sub-resource operations."""

    @vm.command("snapshot")
    @click.argument("op", type=click.Choice(["list", "create", "delete", "revert"]))
    @click.argument("vm_id")
    @click.argument("snapshot_id", required=False)
    @click.pass_obj
    def snapshot(inv, op, vm_id, snapshot_id):
        """Manage VM snapshots."""
        base = f"/rest/v1/vms/{vm_id}/snapshots"
        with inv.client_for("neo") as client:
            if op == "list":
                _emit(inv, client.list_all(base, list_key="results"))
            elif op == "create":
                client.request("POST", base, json_body={})
            elif op == "delete":
                client.request("DELETE", f"{base}/{snapshot_id}")
            elif op == "revert":
                client.request("POST", f"{base}/{snapshot_id}/revert", json_body={})

    return vm


def build_cluster_group() -> click.Group:
    @click.group(name="cluster")
    def cluster():
        """NativeEdge HA cluster lifecycle."""

    @cluster.command("list")
    @click.pass_obj
    def _list(inv):
        """List HA clusters."""
        with inv.client_for("neo") as client:
            _emit(inv, client.list_all("/rest/v1/endpoints", list_key="results", params={"type": "CLUSTER"}))

    @cluster.command("preflight")
    @click.argument("cluster_id")
    @click.pass_obj
    def preflight(inv, cluster_id):
        """Run HA cluster preflight checks."""
        with inv.client_for("neo") as client:
            resp = client.request("POST", f"/rest/v1/endpoints/{cluster_id}/cluster/preflight", json_body={})
        if resp is not None:
            click.echo(f"cluster {cluster_id}: preflight started")

    return cluster
