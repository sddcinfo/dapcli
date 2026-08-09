"""Lifecycle operation entrypoints invoked by the DAP mgmtworker.

Every mutating operation reconciles first: look up the resource by name,
adopt it if it exists, persist identifiers immediately, then act. Delete
operations swallow ``not found`` errors so retries converge to the
desired state.
"""

from __future__ import annotations

import contextlib
import re

from cloudify import ctx
from cloudify.decorators import operation
from cloudify.exceptions import NonRecoverableError

from .govc import GovcClient, GovcError, HostConnection
from .reconcile import find_snapshot_by_name, find_vm_by_name

# --- helpers --------------------------------------------------------------


def _client_for_host_node() -> GovcClient:
    p = ctx.node.properties
    conn = HostConnection(
        host=p["host"],
        user=p.get("user") or "root",
        password=p["password"],
        verify_tls=bool(p.get("verify_tls", True)),
        ca_bundle=p.get("ca_bundle") or None,
        thumbprint=p.get("thumbprint") or None,
    )
    return GovcClient(conn, logger=ctx.logger)


def _client_for_dependent_node() -> GovcClient:
    """Build a GovcClient from the related Host node's properties."""
    for rel in ctx.instance.relationships:
        target_props = rel.target.node.properties
        if "host" in target_props and "password" in target_props:
            conn = HostConnection(
                host=target_props["host"],
                user=target_props.get("user") or "root",
                password=target_props["password"],
                verify_tls=bool(target_props.get("verify_tls", True)),
                ca_bundle=target_props.get("ca_bundle") or None,
                thumbprint=target_props.get("thumbprint") or None,
            )
            return GovcClient(conn, logger=ctx.logger)
    raise NonRecoverableError("no connected_to esxi.nodes.Host relationship found")


def _is_not_found(e: GovcError) -> bool:
    msg = (e.stderr or "").lower()
    return "not found" in msg or "no such" in msg or "does not exist" in msg


_IP_RE = re.compile(r"(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})")


def _ensure_powered_on(govc: GovcClient, name: str) -> None:
    try:
        govc.run("vm.power", "-on", name)
    except GovcError as e:
        if "already" in (e.stderr or "").lower():
            return
        raise


def _collect_ip_best_effort(govc: GovcClient, name: str, timeout: str) -> None:
    try:
        out = govc.run("vm.ip", "-wait", timeout, name, check=False)
    except GovcError as e:
        ctx.logger.warning("vm.ip lookup failed for %r: %s", name, e)
        return
    if not isinstance(out, str):
        return
    m = _IP_RE.search(out)
    if m:
        ctx.instance.runtime_properties["ip"] = m.group(1)
        ctx.instance.update()
        ctx.logger.info("VM %r reported IP %s", name, m.group(1))
    else:
        ctx.logger.info("VM %r did not report an IP within %s", name, timeout)


# --- Host -----------------------------------------------------------------


@operation
def probe_host(**kwargs):
    """Run ``govc about`` to confirm reachability and credentials."""
    govc = _client_for_host_node()
    try:
        info = govc.run("about", json_out=True)
    except GovcError as e:
        raise NonRecoverableError(
            f"ESXi probe failed for host {ctx.node.properties['host']}: {e}"
        ) from e
    about = info.get("about", {}) if isinstance(info, dict) else {}
    api_type = about.get("apiType") or about.get("ApiType") or "?"
    ctx.logger.info(
        "ESXi probe OK: %s %s (api_type=%s)",
        about.get("fullName") or about.get("FullName") or "?",
        about.get("version") or "?",
        api_type,
    )
    if api_type and api_type.lower() not in ("hostagent", "host"):
        ctx.logger.warning(
            "Host responded with api_type=%r. This plugin targets standalone "
            "ESXi (HostAgent). vCenter clusters are handled by nativeedge-plugin.",
            api_type,
        )


@operation
def record_host_facts(**kwargs):
    """Capture ESXi version, build, API type, and the VM inventory snapshot."""
    govc = _client_for_host_node()
    info = govc.run("about", json_out=True)
    about = info.get("about", {}) if isinstance(info, dict) else {}
    ctx.instance.runtime_properties["esxi_version"] = (
        about.get("version") or about.get("Version") or ""
    )
    ctx.instance.runtime_properties["esxi_build"] = about.get("build") or about.get("Build") or ""
    ctx.instance.runtime_properties["esxi_api_type"] = (
        about.get("apiType") or about.get("ApiType") or ""
    )
    try:
        listing = govc.run("ls", "/ha-datacenter/vm", check=False)
    except GovcError as e:
        ctx.logger.warning("VM listing skipped: %s", e)
        listing = ""
    listing_str = listing if isinstance(listing, str) else ""
    names = [line.rsplit("/", 1)[-1] for line in listing_str.strip().splitlines() if line.strip()]
    vms: list[dict] = []
    for name in names:
        try:
            detail = govc.run("vm.info", name, json_out=True)
        except GovcError as e:
            ctx.logger.warning("vm.info(%r) failed: %s", name, e)
            continue
        if not isinstance(detail, dict):
            continue
        vm_list = detail.get("virtualMachines") or detail.get("VirtualMachines") or []
        if not vm_list:
            continue
        v = vm_list[0]
        summary = v.get("summary") or v.get("Summary") or {}
        runtime = summary.get("runtime") or summary.get("Runtime") or {}
        config = summary.get("config") or summary.get("Config") or {}
        self_ref = v.get("self") or v.get("Self") or {}
        vms.append(
            {
                "name": name,
                "moid": self_ref.get("value") or self_ref.get("Value") or "",
                "power_state": runtime.get("powerState") or runtime.get("PowerState") or "",
                "cpu": config.get("numCpu") or config.get("NumCpu") or 0,
                "memory_mb": config.get("memorySizeMB") or config.get("MemorySizeMB") or 0,
                "guest_id": config.get("guestId") or config.get("GuestId") or "",
            }
        )
    ctx.instance.runtime_properties["vms"] = vms
    ctx.logger.info(
        "Host facts recorded: version=%s build=%s vms=%d",
        ctx.instance.runtime_properties["esxi_version"],
        ctx.instance.runtime_properties["esxi_build"],
        len(vms),
    )


@operation
def noop_op(**kwargs):
    """Explicit no-op. Host delete has nothing to tear down."""
    return


# --- VM -------------------------------------------------------------------


@operation
def create_vm(**kwargs):
    """Reconcile-first VM creation. Adopts an existing VM or imports the OVA."""
    p = ctx.node.properties
    name = p["name"]
    govc = _client_for_dependent_node()

    existing = find_vm_by_name(govc, name)
    if existing:
        ctx.logger.info("VM %r already exists (moid=%s); adopting.", name, existing)
        ctx.instance.runtime_properties["vm_moid"] = existing
        ctx.instance.runtime_properties["vm_name"] = name
        ctx.instance.update()
        if p.get("power_on", True):
            _ensure_powered_on(govc, name)
        if p.get("wait_for_ip"):
            _collect_ip_best_effort(govc, name, p.get("ip_wait_timeout", "5m"))
        return

    ova_url = p.get("ova_url")
    if not ova_url:
        raise NonRecoverableError(f"VM {name!r} does not exist and ova_url is empty")

    ctx.logger.info("Importing OVA for VM %r from %s", name, ova_url)
    try:
        govc.run(
            "import.ova",
            "-name",
            name,
            "-ds",
            p["datastore"],
            "-net",
            p.get("network", "VM Network"),
            ova_url,
            timeout=1800.0,
        )
    except GovcError as e:
        raise NonRecoverableError(f"OVA import failed for {name!r}: {e}") from e

    moid = find_vm_by_name(govc, name)
    if not moid:
        raise NonRecoverableError(f"VM {name!r} import.ova succeeded but the VM is not found")
    ctx.instance.runtime_properties["vm_moid"] = moid
    ctx.instance.runtime_properties["vm_name"] = name
    ctx.instance.update()

    if p.get("power_on", True):
        _ensure_powered_on(govc, name)
    if p.get("wait_for_ip"):
        _collect_ip_best_effort(govc, name, p.get("ip_wait_timeout", "5m"))


@operation
def configure_vm(**kwargs):
    """Apply CPU/memory reshape. No-op if the VM is absent."""
    p = ctx.node.properties
    name = ctx.instance.runtime_properties.get("vm_name") or p["name"]
    govc = _client_for_dependent_node()
    if not find_vm_by_name(govc, name):
        return
    argv = ["vm.change", "-vm", name]
    if p.get("cpu"):
        argv += ["-c", str(p["cpu"])]
    if p.get("memory_mb"):
        argv += ["-m", str(p["memory_mb"])]
    if len(argv) > 3:
        govc.run(*argv)


@operation
def start_vm(**kwargs):
    govc = _client_for_dependent_node()
    name = ctx.instance.runtime_properties.get("vm_name") or ctx.node.properties["name"]
    _ensure_powered_on(govc, name)
    if ctx.node.properties.get("wait_for_ip"):
        _collect_ip_best_effort(govc, name, ctx.node.properties.get("ip_wait_timeout", "5m"))


@operation
def stop_vm(**kwargs):
    govc = _client_for_dependent_node()
    name = ctx.instance.runtime_properties.get("vm_name") or ctx.node.properties["name"]
    try:
        govc.run("vm.power", "-off", "-force", name)
    except GovcError as e:
        if _is_not_found(e) or "already" in e.stderr.lower():
            return
        raise


@operation
def delete_vm(**kwargs):
    govc = _client_for_dependent_node()
    name = ctx.instance.runtime_properties.get("vm_name") or ctx.node.properties["name"]
    with contextlib.suppress(GovcError):
        govc.run("vm.power", "-off", "-force", name)
    try:
        govc.run("vm.destroy", name)
    except GovcError as e:
        if not _is_not_found(e):
            raise NonRecoverableError(f"vm.destroy failed for {name!r}: {e}") from e
        ctx.logger.info("delete_vm: %r already gone; treating as success.", name)
    for k in ("vm_moid", "vm_name", "ip"):
        ctx.instance.runtime_properties.pop(k, None)


# --- Snapshot -------------------------------------------------------------


def _resolve_vm_name_for_snapshot() -> str:
    for rel in ctx.instance.relationships:
        target = rel.target
        target_name = target.instance.runtime_properties.get(
            "vm_name"
        ) or target.node.properties.get("name")
        if target_name:
            return target_name
    raise NonRecoverableError("Snapshot node has no contained_in VM relationship")


@operation
def create_snapshot(**kwargs):
    p = ctx.node.properties
    name = p["name"]
    govc = _client_for_dependent_node()
    vm_name = _resolve_vm_name_for_snapshot()
    existing = find_snapshot_by_name(govc, vm_name, name)
    if existing:
        ctx.instance.runtime_properties["snapshot_moid"] = existing
        ctx.instance.runtime_properties["snapshot_name"] = name
        ctx.instance.update()
        return
    argv = ["snapshot.create", "-vm", vm_name]
    if p.get("description"):
        argv += ["-d", p["description"]]
    if p.get("memory"):
        argv += ["-m"]
    if p.get("quiesce"):
        argv += ["-q"]
    argv += [name]
    govc.run(*argv)
    moid = find_snapshot_by_name(govc, vm_name, name)
    if moid:
        ctx.instance.runtime_properties["snapshot_moid"] = moid
    ctx.instance.runtime_properties["snapshot_name"] = name
    ctx.instance.update()


@operation
def delete_snapshot(**kwargs):
    name = ctx.instance.runtime_properties.get("snapshot_name") or ctx.node.properties["name"]
    govc = _client_for_dependent_node()
    vm_name = _resolve_vm_name_for_snapshot()
    try:
        govc.run("snapshot.remove", "-vm", vm_name, name)
    except GovcError as e:
        if not _is_not_found(e):
            raise
    for k in ("snapshot_moid", "snapshot_name"):
        ctx.instance.runtime_properties.pop(k, None)
