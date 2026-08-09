"""CliRunner happy-paths for `dap blueprint ...`."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from click.testing import CliRunner

from dap.blueprint import commands as bp_commands
from dap.bootstrap import BootstrapResult
from dap.config import ClusterConfig

CFG = ClusterConfig(
    name="ut",
    portal_url="https://dap-portal.example.com",
    orchestrator_url="https://dap-orchestrator.example.com",
    realm="00000000-0000-0000-0000-000000000001",
    org_id="00000000-0000-0000-0000-000000000001",
)
ADMIN = BootstrapResult(
    client_id="00000000-0000-0000-0000-000000000010",
    client_secret="plaintext-test-value",
    role_id="",
    role_name="Administrator",
    cluster="ut",
)


def _patch_auth():
    """Patch the auth resolver so commands skip real session lookup."""
    return patch.object(
        bp_commands,
        "_resolve_auth",
        lambda name: (None, ADMIN),
    )


def _patch_config():
    return patch.object(bp_commands, "load_config", lambda: CFG)


def test_blueprint_list_renders_each_row() -> None:
    rows = [
        {"id": "hello", "state": "uploaded", "main_file_name": "blueprint.yaml"},
    ]
    with _patch_auth(), _patch_config(), patch.object(bp_commands, "list_blueprints", lambda *a, **kw: rows):
        runner = CliRunner()
        result = runner.invoke(bp_commands.blueprint, ["list"])
    assert result.exit_code == 0
    assert "hello" in result.output
    assert "uploaded" in result.output


def test_blueprint_upload_defaults_id_to_source_basename(tmp_path: Path) -> None:
    src = tmp_path / "hello"
    src.mkdir()
    (src / "blueprint.yaml").write_text("foo: bar\n")

    captured: dict = {}

    def fake_upload(cfg, source_dir, bp_id, main_file, **kw):
        captured["source"] = source_dir
        captured["id"] = bp_id
        captured["main"] = main_file
        return {"state": "uploaded", "main_file_name": main_file}

    with _patch_auth(), _patch_config(), patch.object(bp_commands, "upload_blueprint", fake_upload):
        runner = CliRunner()
        result = runner.invoke(bp_commands.blueprint, ["upload", str(src)])
    assert result.exit_code == 0, result.output
    assert captured["id"] == "hello"
    assert captured["main"] == "blueprint.yaml"
    assert captured["source"].name == "hello"


def test_blueprint_deploy_runs_workflow_and_dumps_runtime_props() -> None:
    captured: dict = {}

    def fake_create(cfg, dep_id, bp_id, inputs, **kw):
        captured["dep_id"] = dep_id
        captured["bp_id"] = bp_id
        captured["inputs"] = inputs
        return {"id": dep_id}

    def fake_execute(cfg, dep_id, workflow, **kw):
        captured["workflow"] = workflow
        return {"id": "exec-1", "status": "pending"}

    def fake_wait(cfg, exe_id, **kw):
        return {"id": exe_id, "status": "terminated"}

    def fake_runtime(cfg, dep_id, **kw):
        return [
            {
                "id": "hello_abc",
                "node_id": "hello",
                "runtime_properties": {
                    "dap_hello_greeting": "hi",
                    "bmc_password": "should-be-redacted",
                },
            }
        ]

    with (
        _patch_auth(),
        _patch_config(),
        patch.object(bp_commands, "create_deployment", fake_create),
        patch.object(bp_commands, "execute_workflow", fake_execute),
        patch.object(bp_commands, "wait_execution", fake_wait),
        patch.object(bp_commands, "fetch_runtime_properties", fake_runtime),
    ):
        runner = CliRunner()
        result = runner.invoke(
            bp_commands.blueprint,
            [
                "deploy",
                "hello-1",
                "--blueprint",
                "hello",
                "--inputs",
                '{"greeting":"hi"}',
            ],
        )
    assert result.exit_code == 0, result.output
    assert captured["dep_id"] == "hello-1"
    assert captured["bp_id"] == "hello"
    assert captured["inputs"] == {"greeting": "hi"}
    assert captured["workflow"] == "install"
    # runtime_properties dumped, but bmc_password masked.
    assert "dap_hello_greeting" in result.output
    assert "should-be-redacted" not in result.output
    assert "<redacted>" in result.output


def test_blueprint_reload_does_not_call_create_deployment() -> None:
    """`reload` MUST skip create_deployment -- the whole point is to
    re-run the playbook on an existing deployment, reusing the
    cached ansible venv. If reload calls create_deployment, the
    user pays the full 8-15 min cold start every iteration.
    """
    captured: dict = {}

    def fake_create(*a, **kw):
        captured["create_called"] = True

    def fake_execute(cfg, dep_id, workflow, **kw):
        captured["dep_id"] = dep_id
        captured["workflow"] = workflow
        captured["parameters"] = kw.get("parameters")
        return {"id": "exec-1", "status": "pending"}

    def fake_wait(cfg, exe_id, **kw):
        return {"id": exe_id, "status": "terminated"}

    with (
        _patch_auth(),
        _patch_config(),
        patch.object(bp_commands, "create_deployment", fake_create),
        patch.object(bp_commands, "execute_workflow", fake_execute),
        patch.object(bp_commands, "wait_execution", fake_wait),
        patch.object(bp_commands, "fetch_runtime_properties", lambda *a, **kw: []),
    ):
        runner = CliRunner()
        result = runner.invoke(
            bp_commands.blueprint,
            ["reload", "hello-1", "--parameters", '{"run_data":{"greeting":"x"}}'],
        )
    assert result.exit_code == 0, result.output
    assert "create_called" not in captured, "reload MUST NOT call create_deployment"
    assert captured["dep_id"] == "hello-1"
    assert captured["workflow"] == "reload_ansible_playbook"
    assert captured["parameters"] == {"run_data": {"greeting": "x"}}


def test_blueprint_logs_resolves_latest_when_execution_id_missing() -> None:
    def fake_latest(cfg, dep_id, **kw):
        return {"id": "exec-newest", "workflow_id": "install", "status": "terminated"}

    def fake_events(cfg, exec_id, **kw):
        return [
            {
                "reported_timestamp": "2026-05-20T01:23:45.000Z",
                "event_type": "task_succeeded",
                "message": "playbook ran",
            }
        ]

    with (
        _patch_auth(),
        _patch_config(),
        patch.object(bp_commands, "latest_execution", fake_latest),
        patch.object(bp_commands, "fetch_events", fake_events),
    ):
        runner = CliRunner()
        result = runner.invoke(bp_commands.blueprint, ["logs", "hello-1"])
    assert result.exit_code == 0, result.output
    assert "exec-newest" in result.output
    assert "task_succeeded" in result.output
    assert "playbook ran" in result.output


def test_blueprint_delete_passes_force_flag() -> None:
    captured: dict = {}

    def fake_delete(cfg, bp_id, **kw):
        captured["bp_id"] = bp_id
        captured["force"] = kw.get("force")

    with _patch_auth(), _patch_config(), patch.object(bp_commands, "delete_blueprint", fake_delete):
        runner = CliRunner()
        result = runner.invoke(
            bp_commands.blueprint,
            [
                "delete",
                "hello",
                "--force",
            ],
        )
    assert result.exit_code == 0, result.output
    assert captured["bp_id"] == "hello"
    assert captured["force"] is True


def test_blueprint_deploy_merges_inputs_file_then_inline() -> None:
    """`--inputs '<json>'` overrides any keys from `--inputs-file`."""
    captured: dict = {}

    def fake_create(cfg, dep_id, bp_id, inputs, **kw):
        captured["inputs"] = inputs

    with (
        _patch_auth(),
        _patch_config(),
        patch.object(bp_commands, "create_deployment", fake_create),
        patch.object(bp_commands, "execute_workflow", lambda *a, **kw: {"id": "x", "status": "p"}),
        patch.object(bp_commands, "wait_execution", lambda *a, **kw: {"id": "x", "status": "terminated"}),
        patch.object(bp_commands, "fetch_runtime_properties", lambda *a, **kw: []),
    ):
        runner = CliRunner()
        with runner.isolated_filesystem():
            Path("base.json").write_text(
                json.dumps({"greeting": "from-file", "extra": "kept"}),
            )
            result = runner.invoke(
                bp_commands.blueprint,
                [
                    "deploy",
                    "d1",
                    "--blueprint",
                    "hello",
                    "--inputs-file",
                    "base.json",
                    "--inputs",
                    '{"greeting":"overridden"}',
                ],
            )
    assert result.exit_code == 0, result.output
    # Inline JSON wins for `greeting`; file-only `extra` survives.
    assert captured["inputs"] == {"greeting": "overridden", "extra": "kept"}
