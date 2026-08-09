"""Extension dispatch: discover + resolve dap-* and exec passthrough."""

import stat
from unittest.mock import patch

from click.testing import CliRunner

from dap.cli import cli
from dap.rest.extension import discover_extensions, find_extension


def _make_exec(path):
    path.write_text("#!/bin/sh\necho hi\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def test_find_extension_resolves_dap_prefix():
    def which(name):
        return f"/usr/bin/{name}" if name in ("dap-foo", "dap-bar") else None

    assert find_extension("foo", which=which) == "/usr/bin/dap-foo"
    assert find_extension("bar", which=which) == "/usr/bin/dap-bar"
    assert find_extension("none", which=which) is None


def test_discover_lists_executables(tmp_path):
    _make_exec(tmp_path / "dap-alpha")
    _make_exec(tmp_path / "dap-beta")
    (tmp_path / "unrelated").write_text("x")
    found = dict(discover_extensions(path_env=str(tmp_path)))
    assert "alpha" in found and "beta" in found
    assert "unrelated" not in found


def test_unknown_command_execs_extension_with_argv():
    captured = {}

    def fake_execvp(file, args):
        captured["file"] = file
        captured["args"] = args
        raise SystemExit(0)

    with patch("dap.rest.extension.find_extension", return_value="/usr/bin/dap-thing"):
        with patch("dap.rest.extension.os.execvp", side_effect=fake_execvp):
            CliRunner().invoke(cli, ["thing", "--flag", "value", "arg"], standalone_mode=True)
    assert captured["file"] == "/usr/bin/dap-thing"
    # original argv (minus the subcommand name) passed through verbatim
    assert captured["args"] == ["/usr/bin/dap-thing", "--flag", "value", "arg"]


def test_extension_list_command(tmp_path, monkeypatch):
    _make_exec(tmp_path / "dap-alpha")
    monkeypatch.setenv("PATH", str(tmp_path))
    result = CliRunner().invoke(cli, ["extension", "list"])
    assert "alpha" in result.output


def test_unknown_command_without_extension_errors():
    with patch("dap.rest.extension.find_extension", return_value=None):
        result = CliRunner().invoke(cli, ["definitely-not-a-command"])
    assert result.exit_code != 0
