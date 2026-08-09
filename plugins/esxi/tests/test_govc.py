"""GovcClient subprocess + env tests."""

from __future__ import annotations

import pytest

pytest.importorskip("esxi_plugin", reason="esxi_plugin not installed")

import json
import subprocess
from types import SimpleNamespace

import pytest

from esxi_plugin.govc import GovcClient, GovcError, HostConnection, _redact


def _stub_run(stdout: bytes = b"", stderr: bytes = b"", returncode: int = 0):
    def runner(*args, **kwargs):
        runner.last = SimpleNamespace(args=args, kwargs=kwargs)
        return subprocess.CompletedProcess(
            args=args[0] if args else [],
            returncode=returncode,
            stdout=stdout,
            stderr=stderr,
        )

    runner.last = None
    return runner


def test_default_tls_verify_is_true(monkeypatch, tmp_path):
    binary = tmp_path / "govc"
    binary.write_text("")
    binary.chmod(0o755)
    monkeypatch.setattr("esxi_plugin.govc.resource_filename", lambda *_: str(binary))
    monkeypatch.setattr(subprocess, "run", _stub_run(stdout=b'{"ok":true}'))

    GovcClient(HostConnection("esxi.example.com", "root", "hunter2")).run("about")
    env = subprocess.run.last.kwargs["env"]
    assert env["GOVC_INSECURE"] == "false"
    assert env["GOVC_USERNAME"] == "root"
    assert env["GOVC_PASSWORD"] == "hunter2"
    assert env["GOVC_DATACENTER"] == "ha-datacenter"


def test_insecure_logs_warning(monkeypatch, tmp_path):
    binary = tmp_path / "govc"
    binary.write_text("")
    binary.chmod(0o755)
    monkeypatch.setattr("esxi_plugin.govc.resource_filename", lambda *_: str(binary))
    captured: list[str] = []

    class _L:
        def warning(self, msg, *a):
            captured.append(msg % a if a else msg)

    GovcClient(
        HostConnection("esxi.example.com", "root", "hunter2", verify_tls=False),
        logger=_L(),
    )
    assert any("TLS verification disabled" in m for m in captured)


def test_password_redacted_from_stderr(monkeypatch, tmp_path):
    binary = tmp_path / "govc"
    binary.write_text("")
    binary.chmod(0o755)
    monkeypatch.setattr("esxi_plugin.govc.resource_filename", lambda *_: str(binary))
    monkeypatch.setattr(
        subprocess,
        "run",
        _stub_run(stderr=b"login failed with password=hunter2", returncode=1),
    )
    govc = GovcClient(HostConnection("esxi.example.com", "root", "hunter2"))
    with pytest.raises(GovcError) as exc:
        govc.run("about")
    assert "hunter2" not in str(exc.value)
    assert "[redacted]" in str(exc.value)


def test_password_never_on_argv(monkeypatch, tmp_path):
    binary = tmp_path / "govc"
    binary.write_text("")
    binary.chmod(0o755)
    monkeypatch.setattr("esxi_plugin.govc.resource_filename", lambda *_: str(binary))
    monkeypatch.setattr(subprocess, "run", _stub_run(stdout=b""))
    GovcClient(HostConnection("x", "root", "hunter2")).run("vm.info", "my-vm")
    argv = subprocess.run.last.args[0]
    assert "hunter2" not in " ".join(argv)


def test_json_flag_inserted_before_positional(monkeypatch, tmp_path):
    """``-json`` must precede positional args; govc's parser stops at the
    first positional and silently drops trailing flags.
    """
    binary = tmp_path / "govc"
    binary.write_text("")
    binary.chmod(0o755)
    monkeypatch.setattr("esxi_plugin.govc.resource_filename", lambda *_: str(binary))
    monkeypatch.setattr(subprocess, "run", _stub_run(stdout=b'{"ok":true}'))
    GovcClient(HostConnection("x", "root", "y")).run("vm.info", "my-vm", json_out=True)
    argv = subprocess.run.last.args[0]
    assert argv[1:] == ["vm.info", "-json", "my-vm"]


def test_json_parse_error(monkeypatch, tmp_path):
    binary = tmp_path / "govc"
    binary.write_text("")
    binary.chmod(0o755)
    monkeypatch.setattr("esxi_plugin.govc.resource_filename", lambda *_: str(binary))
    monkeypatch.setattr(subprocess, "run", _stub_run(stdout=b"not json"))
    with pytest.raises(GovcError, match="parse govc JSON"):
        GovcClient(HostConnection("x", "root", "y")).run("about", json_out=True)


def test_json_decode_path(monkeypatch, tmp_path):
    binary = tmp_path / "govc"
    binary.write_text("")
    binary.chmod(0o755)
    monkeypatch.setattr("esxi_plugin.govc.resource_filename", lambda *_: str(binary))
    monkeypatch.setattr(
        subprocess,
        "run",
        _stub_run(stdout=json.dumps({"about": {"version": "8.0.3"}}).encode()),
    )
    out = GovcClient(HostConnection("x", "root", "y")).run("about", json_out=True)
    assert out["about"]["version"] == "8.0.3"


def test_ca_bundle_and_thumbprint(monkeypatch, tmp_path):
    binary = tmp_path / "govc"
    binary.write_text("")
    binary.chmod(0o755)
    monkeypatch.setattr("esxi_plugin.govc.resource_filename", lambda *_: str(binary))
    monkeypatch.setattr(subprocess, "run", _stub_run(stdout=b""))
    GovcClient(
        HostConnection("x", "root", "y", ca_bundle="/etc/ca.pem", thumbprint="AA:BB"),
    ).run("about")
    env = subprocess.run.last.kwargs["env"]
    assert env["GOVC_TLS_CA_CERTS"] == "/etc/ca.pem"
    assert env["GOVC_TLS_KNOWN_HOSTS"] == "AA:BB"
    assert env["GOVC_INSECURE"] == "false"


def test_redact_empty_password_noop():
    assert _redact("nothing", HostConnection("x", "root", "")) == "nothing"
