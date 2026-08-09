"""auth whoami / can-i read identity from the bearer's JWT claims."""

import base64
import json

from click.testing import CliRunner

from dap.cli import cli


def _jwt(claims: dict) -> str:
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"eyJhbGciOiJub25lIn0.{payload}.sig"


SA = _jwt(
    {
        "sub": "00000000-0000-0000-0000-000000000010",
        "sub_type": "client",
        "name": "svc-admin",
        "org_id": "00000000-0000-0000-0000-000000000001",
        "roles": ["Portal Administrator"],
    }
)


def _run(args):
    # --token + --server bypass the contexts store; whoami decodes the token
    return CliRunner().invoke(cli, ["--token", SA, "--server", "https://p", *args])


def test_whoami_shows_service_account_and_roles():
    out = _run(["auth", "whoami"]).output
    assert "Service Account" in out
    assert "svc-admin" in out
    assert "Portal Administrator" in out


def test_can_i_yes_exit_zero():
    result = _run(["auth", "can-i", "--role", "portal administrator"])  # case-insensitive
    assert result.exit_code == 0 and "yes" in result.output


def test_can_i_no_exit_one():
    result = _run(["auth", "can-i", "--role", "Nonexistent Role"])
    assert result.exit_code == 1 and "no" in result.output
