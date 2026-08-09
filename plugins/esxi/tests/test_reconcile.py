from __future__ import annotations

import pytest

pytest.importorskip("esxi_plugin", reason="esxi_plugin not installed")

from unittest.mock import MagicMock

import pytest

from esxi_plugin.govc import GovcError
from esxi_plugin.reconcile import find_snapshot_by_name, find_vm_by_name


def test_find_vm_returns_moid_when_present():
    govc = MagicMock()
    govc.run.return_value = {
        "virtualMachines": [{"self": {"type": "VirtualMachine", "value": "vm-42"}}]
    }
    assert find_vm_by_name(govc, "smoke-01") == "vm-42"


def test_find_vm_returns_none_for_empty_list():
    govc = MagicMock()
    govc.run.return_value = {"virtualMachines": []}
    assert find_vm_by_name(govc, "smoke-01") is None


def test_find_vm_handles_not_found_govc_error():
    govc = MagicMock()
    govc.run.side_effect = GovcError(1, ["vm.info"], "vm 'x' not found")
    assert find_vm_by_name(govc, "x") is None


def test_find_vm_reraises_other_errors():
    govc = MagicMock()
    govc.run.side_effect = GovcError(1, ["vm.info"], "auth failed")
    with pytest.raises(GovcError):
        find_vm_by_name(govc, "x")


def test_find_snapshot_walks_tree():
    govc = MagicMock()
    govc.run.return_value = {
        "ChildSnapshotList": [
            {
                "Name": "before-upgrade",
                "Snapshot": {"Type": "VirtualMachineSnapshot", "Value": "snapshot-99"},
                "ChildSnapshotList": [],
            }
        ]
    }
    assert find_snapshot_by_name(govc, "smoke-01", "before-upgrade") == "snapshot-99"


def test_find_snapshot_case_insensitive():
    govc = MagicMock()
    govc.run.return_value = {
        "childSnapshotList": [{"name": "Daily-Backup", "snapshot": {"value": "snap-7"}}]
    }
    assert find_snapshot_by_name(govc, "smoke-01", "daily-backup") == "snap-7"


def test_find_snapshot_none_when_missing():
    govc = MagicMock()
    govc.run.return_value = {"childSnapshotList": []}
    assert find_snapshot_by_name(govc, "smoke-01", "nope") is None
