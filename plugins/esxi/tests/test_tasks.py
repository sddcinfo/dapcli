from __future__ import annotations

import pytest

pytest.importorskip("esxi_plugin", reason="esxi_plugin not installed")

from unittest.mock import MagicMock, patch

import pytest

from tests.conftest import StubRelationship, make_host_target  # type: ignore

_HOST_PROPS = {
    "host": "esxi.example.com",
    "user": "root",
    "password": "hunter2",
    "verify_tls": True,
}


def _wire_vm_node(fake_ctx, name="smoke-01", **overrides):
    fake_ctx.node.properties = {
        "name": name,
        "ova_url": "https://example.com/photon.ova",
        "datastore": "ds-1",
        "network": "VM Network",
        "cpu": 2,
        "memory_mb": 4096,
        "power_on": True,
        "wait_for_ip": False,
        "ip_wait_timeout": "5m",
        **overrides,
    }
    fake_ctx.instance.relationships = [StubRelationship(target=make_host_target(_HOST_PROPS))]


def test_create_vm_adopts_existing(fake_ctx):
    _wire_vm_node(fake_ctx)
    with (
        patch("esxi_plugin.tasks.GovcClient") as MClient,
        patch("esxi_plugin.tasks.find_vm_by_name", return_value="vm-42"),
    ):
        client = MagicMock()
        client.run.return_value = {}
        MClient.return_value = client
        from esxi_plugin import tasks

        tasks.create_vm()
    assert fake_ctx.instance.runtime_properties["vm_moid"] == "vm-42"
    assert any(c.args[:2] == ("vm.power", "-on") for c in client.run.call_args_list)


def test_create_vm_imports_when_absent(fake_ctx):
    _wire_vm_node(fake_ctx)
    with (
        patch("esxi_plugin.tasks.GovcClient") as MClient,
        patch("esxi_plugin.tasks.find_vm_by_name", side_effect=[None, "vm-77"]),
    ):
        client = MagicMock()
        client.run.return_value = ""
        MClient.return_value = client
        from esxi_plugin import tasks

        tasks.create_vm()
    assert fake_ctx.instance.runtime_properties["vm_moid"] == "vm-77"
    assert client.run.call_args_list[0].args[0] == "import.ova"


def test_create_vm_no_ova_no_existing_fails(fake_ctx):
    _wire_vm_node(fake_ctx, ova_url=None)
    from cloudify.exceptions import NonRecoverableError

    with (
        patch("esxi_plugin.tasks.GovcClient"),
        patch("esxi_plugin.tasks.find_vm_by_name", return_value=None),
    ):
        from esxi_plugin import tasks

        with pytest.raises(NonRecoverableError, match="ova_url is empty"):
            tasks.create_vm()


def test_create_vm_no_wait_for_ip_skips_lookup(fake_ctx):
    _wire_vm_node(fake_ctx, wait_for_ip=False)
    with (
        patch("esxi_plugin.tasks.GovcClient") as MClient,
        patch("esxi_plugin.tasks.find_vm_by_name", return_value="vm-1"),
    ):
        client = MagicMock()
        client.run.return_value = {}
        MClient.return_value = client
        from esxi_plugin import tasks

        tasks.create_vm()
    assert all(c.args[0] != "vm.ip" for c in client.run.call_args_list)
    assert "ip" not in fake_ctx.instance.runtime_properties


def test_create_vm_with_wait_for_ip_collects_ip(fake_ctx):
    _wire_vm_node(fake_ctx, wait_for_ip=True)
    with (
        patch("esxi_plugin.tasks.GovcClient") as MClient,
        patch("esxi_plugin.tasks.find_vm_by_name", return_value="vm-1"),
    ):
        client = MagicMock()

        def runner(*args, **kwargs):
            if args[0] == "vm.ip":
                return "192.0.2.42\n"
            return {}

        client.run.side_effect = runner
        MClient.return_value = client
        from esxi_plugin import tasks

        tasks.create_vm()
    assert fake_ctx.instance.runtime_properties["ip"] == "192.0.2.42"


def test_delete_vm_swallows_not_found(fake_ctx):
    _wire_vm_node(fake_ctx)
    fake_ctx.instance.runtime_properties["vm_moid"] = "vm-7"
    fake_ctx.instance.runtime_properties["vm_name"] = "smoke-01"
    from esxi_plugin.govc import GovcError

    with patch("esxi_plugin.tasks.GovcClient") as MClient:
        client = MagicMock()

        def runner(*args, **kwargs):
            if args[0] == "vm.destroy":
                raise GovcError(1, list(args), "vm 'smoke-01' not found")
            return ""

        client.run.side_effect = runner
        MClient.return_value = client
        from esxi_plugin import tasks

        tasks.delete_vm()
    assert "vm_moid" not in fake_ctx.instance.runtime_properties


def test_probe_host_logs_api_type(fake_ctx):
    fake_ctx.node.properties = _HOST_PROPS
    with patch("esxi_plugin.tasks.GovcClient") as MClient:
        client = MagicMock()
        client.run.return_value = {
            "about": {"fullName": "VMware ESXi 8.0.3", "version": "8.0.3", "apiType": "HostAgent"}
        }
        MClient.return_value = client
        from esxi_plugin import tasks

        tasks.probe_host()
    info_msgs = [m for level, m in fake_ctx.logger.messages if level == "info"]
    assert any("ESXi probe OK" in m for m in info_msgs)


def test_probe_host_warns_on_vcenter(fake_ctx):
    fake_ctx.node.properties = _HOST_PROPS
    with patch("esxi_plugin.tasks.GovcClient") as MClient:
        client = MagicMock()
        client.run.return_value = {
            "about": {"fullName": "VMware vCenter", "version": "8.0", "apiType": "VirtualCenter"}
        }
        MClient.return_value = client
        from esxi_plugin import tasks

        tasks.probe_host()
    warns = [m for level, m in fake_ctx.logger.messages if level == "warning"]
    assert any("HostAgent" in m for m in warns)
