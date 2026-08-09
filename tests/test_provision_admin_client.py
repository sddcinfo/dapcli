"""Functional tests for :func:`dap.bootstrap.service_account.provision_admin_client`.

The function inserts three rows into iam-mgmt-svc postgres via the
runner proxy, then mints a token to verify the role landed. These
tests stub ``run_in_runner`` (the only subprocess gateway the function
uses) to record the SQL command sequence and replay canned output,
and stub ``mint_onprem_token`` to return a token whose claims either
do or do not carry the requested role.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

import pytest

from dap.auth.token import AccessToken
from dap.bootstrap.service_account import provision_admin_client
from dap.config import ClusterConfig
from dap.errors import DapError

CFG = ClusterConfig(
    name="ut",
    portal_url="https://dap-portal.example.com",
    orchestrator_url="https://dap-orchestrator.example.com",
    realm="00000000-0000-0000-0000-000000000001",
    org_id="00000000-0000-0000-0000-000000000001",
)
TEMPLATE_CLIENT_ID = "00000000-0000-0000-0000-0000000000ff"
TEMPLATE_PLAINTEXT = "template-plaintext"


@dataclass
class _RunnerCall:
    cmd: str
    rc: int
    stdout: str
    stderr: str


class _RunnerStub:
    """Records every run_in_runner call and replays scripted output."""

    def __init__(self, canned: list[tuple[int, str, str]]):
        self.calls: list[str] = []
        self._canned = list(canned)

    def __call__(self, shell_cmd: str, *, timeout: int = 30, config=None):
        self.calls.append(shell_cmd)
        rc, out, err = self._canned.pop(0)
        return rc, out, err


def _admin_token(role: str = "Administrator") -> AccessToken:
    return AccessToken(raw="h.e30.s", expires_in=1800, token_type="Bearer", claims={"roles": [role]})


def test_provision_inserts_all_three_rows_then_verifies_role(tmp_path: Path) -> None:
    """Clean run: SELECT template hash, INSERT role, INSERT client, INSERT link, mint token."""
    runner = _RunnerStub(
        [
            (0, "abcdef==|fedcba==", ""),  # SELECT secret, salt
            (0, "INSERT 0 1\n", ""),  # INSERT role
            (0, "INSERT 0 1\n", ""),  # INSERT client
            (0, "INSERT 0 1\n", ""),  # INSERT client_roles link
        ]
    )
    with (
        patch("dap.bootstrap.service_account.run_in_runner", runner),
        patch("dap.bootstrap.service_account.mint_onprem_token", return_value=_admin_token()),
    ):
        result = provision_admin_client(
            CFG,
            template_client_id=TEMPLATE_CLIENT_ID,
            template_plaintext=TEMPLATE_PLAINTEXT,
            pg_password="pg-superuser-pwd",
            plan_state_root=tmp_path,
        )

    # 4 runner calls: SELECT + 3 INSERTs.
    assert len(runner.calls) == 4
    sql_cmds = [c for c in runner.calls]
    assert "SELECT secret, salt FROM clients" in sql_cmds[0]
    assert "INSERT INTO roles" in sql_cmds[1]
    assert "INSERT INTO clients" in sql_cmds[2]
    assert "INSERT INTO client_roles" in sql_cmds[3]
    # Result reports the planned IDs (deterministic uuid5 of org+name).
    assert result.client_secret == TEMPLATE_PLAINTEXT
    assert result.role_name == "Administrator"
    assert result.cluster == "ut"


def test_provision_aborts_when_template_hash_lookup_fails(tmp_path: Path) -> None:
    runner = _RunnerStub([(1, "", "FATAL: client not found")])
    with (
        patch("dap.bootstrap.service_account.run_in_runner", runner),
        patch("dap.bootstrap.service_account.mint_onprem_token", return_value=_admin_token()),
    ):
        with pytest.raises(DapError, match="could not read template client row"):
            provision_admin_client(
                CFG,
                template_client_id=TEMPLATE_CLIENT_ID,
                template_plaintext=TEMPLATE_PLAINTEXT,
                pg_password="pg-superuser-pwd",
                plan_state_root=tmp_path,
            )
    # Only the SELECT was attempted; no INSERTs.
    assert len(runner.calls) == 1


def test_provision_aborts_when_insert_fails(tmp_path: Path) -> None:
    runner = _RunnerStub(
        [
            (0, "abcdef==|fedcba==", ""),  # SELECT ok
            (0, "INSERT 0 1\n", ""),  # role ok
            (1, "", "ERROR: duplicate key"),  # clients INSERT fails
        ]
    )
    with (
        patch("dap.bootstrap.service_account.run_in_runner", runner),
        patch("dap.bootstrap.service_account.mint_onprem_token", return_value=_admin_token()),
    ):
        with pytest.raises(DapError, match="bootstrap SQL failed"):
            provision_admin_client(
                CFG,
                template_client_id=TEMPLATE_CLIENT_ID,
                template_plaintext=TEMPLATE_PLAINTEXT,
                pg_password="pg-superuser-pwd",
                plan_state_root=tmp_path,
            )


def test_provision_aborts_when_minted_token_lacks_requested_role(tmp_path: Path) -> None:
    """If the SQL all goes in but the token claims do not carry the role, fail loudly."""
    runner = _RunnerStub(
        [
            (0, "abcdef==|fedcba==", ""),
            (0, "INSERT 0 1\n", ""),
            (0, "INSERT 0 1\n", ""),
            (0, "INSERT 0 1\n", ""),
        ]
    )
    no_role_token = AccessToken(raw="h.e30.s", expires_in=1800, token_type="Bearer", claims={"roles": ["Viewer"]})
    with (
        patch("dap.bootstrap.service_account.run_in_runner", runner),
        patch("dap.bootstrap.service_account.mint_onprem_token", return_value=no_role_token),
    ):
        with pytest.raises(DapError, match="token claims do not include role"):
            provision_admin_client(
                CFG,
                template_client_id=TEMPLATE_CLIENT_ID,
                template_plaintext=TEMPLATE_PLAINTEXT,
                pg_password="pg-superuser-pwd",
                plan_state_root=tmp_path,
            )


def test_provision_is_idempotent_via_where_not_exists(tmp_path: Path) -> None:
    """Re-run after a successful first run reuses the planned IDs.

    The state file is consulted before any SQL runs, so the second
    invocation passes the same UUIDs to the WHERE NOT EXISTS guards
    in the INSERT statements. The SQL is identical to the first run.
    """
    canned = [
        (0, "abcdef==|fedcba==", ""),
        (0, "INSERT 0 0\n", ""),  # role row already exists; no-op
        (0, "INSERT 0 0\n", ""),  # client row already exists; no-op
        (0, "INSERT 0 0\n", ""),  # link row already exists; no-op
    ]
    runner_first = _RunnerStub(list(canned))
    with (
        patch("dap.bootstrap.service_account.run_in_runner", runner_first),
        patch("dap.bootstrap.service_account.mint_onprem_token", return_value=_admin_token()),
    ):
        result1 = provision_admin_client(
            CFG,
            template_client_id=TEMPLATE_CLIENT_ID,
            template_plaintext=TEMPLATE_PLAINTEXT,
            pg_password="pg-superuser-pwd",
            plan_state_root=tmp_path,
        )

    runner_second = _RunnerStub(list(canned))
    with (
        patch("dap.bootstrap.service_account.run_in_runner", runner_second),
        patch("dap.bootstrap.service_account.mint_onprem_token", return_value=_admin_token()),
    ):
        result2 = provision_admin_client(
            CFG,
            template_client_id=TEMPLATE_CLIENT_ID,
            template_plaintext=TEMPLATE_PLAINTEXT,
            pg_password="pg-superuser-pwd",
            plan_state_root=tmp_path,
        )

    assert result1.client_id == result2.client_id
    assert result1.role_id == result2.role_id
    # Each SQL command on the second run references the same UUIDs.
    for c1, c2 in zip(runner_first.calls, runner_second.calls, strict=True):
        assert c1 == c2
