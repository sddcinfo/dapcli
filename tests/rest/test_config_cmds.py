"""kubectl-style `dap config` subcommands via CliRunner (isolated store)."""

import pytest
from click.testing import CliRunner

from dap.cli import cli


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr("dap.rest.config.DEFAULT_STORE_PATH", tmp_path / "contexts.json")
    monkeypatch.setattr("dap.rest.credentials.DEFAULT_CREDENTIALS_PATH", tmp_path / "credentials.json")
    return tmp_path


def _run(args, **kw):
    return CliRunner().invoke(cli, args, **kw)


def test_set_cluster_user_context_and_use(isolated):
    assert (
        _run(["config", "set-cluster", "portal", "--server", "https://p", "--insecure-skip-tls-verify"]).exit_code == 0
    )
    assert _run(["config", "set-credentials", "admin", "--token", "raw-tok"]).exit_code == 0
    assert _run(["config", "set-context", "c1", "--cluster", "portal", "--user", "admin", "--use"]).exit_code == 0
    out = _run(["config", "current-context"]).output
    assert out.strip() == "c1"


def test_view_redacts_token(isolated):
    _run(["config", "set-cluster", "portal", "--server", "https://p"])
    _run(["config", "set-credentials", "admin", "--token", "supersecrettoken"])
    out = _run(["config", "view"]).output
    assert "supersecrettoken" not in out
    assert "oken" in out  # last-4 shown


def test_validate_flags_dangling_binding(isolated):
    _run(["config", "set-context", "c1", "--cluster", "ghost", "--user", "nobody", "--use"])
    result = _run(["config", "validate"])
    assert result.exit_code != 0
    assert "does not exist" in result.output


def test_get_contexts_marks_current(isolated):
    _run(["config", "set-cluster", "p", "--server", "https://p"])
    _run(["config", "set-credentials", "u", "--token", "t"])
    _run(["config", "set-context", "c1", "--cluster", "p", "--user", "u", "--use"])
    out = _run(["config", "get-contexts"]).output
    assert "* c1" in out


def test_use_context_unknown_errors(isolated):
    result = _run(["config", "use-context", "nope"])
    assert result.exit_code != 0
