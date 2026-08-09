"""One-shot bootstrap: provision an admin-roled API service account.

DAP 2.0.0.1 has a chicken-and-egg auth problem on a fresh install: the
orchestrator's REST API only accepts on-prem-issued tokens, the on-prem
token-svc validates client credentials against ``iam_mgmt_svc.clients``,
and that table has no operator-usable admin client out of the box. The
portal's OIDC code-flow callback is the documented way to create one,
but the callback handler has an upstream bug (see ``docs/chart-bugs.md``)
that causes intermittent failures.

Until the upstream fix ships, this module provisions the missing admin
service account directly in ``iam_mgmt_svc`` by **cloning the known
hash of an existing internal service account**. The hash algorithm is
private to iam-mgmt-svc, but two rows that share the same
``(secret, salt)`` validate the same plaintext without the caller
needing to reverse the hash.

The operation is:

1. SELECT ``(secret, salt)`` from a template row whose plaintext is
   known to the operator (passed in via env).
2. INSERT a new ``clients`` row with the same hash plus the planned
   client_id plus a customer-realm scope.
3. INSERT a new ``roles`` row (customer-realm Administrator) and a
   linking ``client_roles`` row.

Every write is idempotent (``WHERE NOT EXISTS``). The planned UUIDs are
persisted to a local state file before mutation, so partial-failure
retries reuse the same identifiers and never orphan resources.
"""

from __future__ import annotations

import json
import os
import shlex
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ..auth import mint_onprem_token
from ..config import ClusterConfig
from ..errors import DapError
from ..kube import RunnerConfig, run_in_runner
from .state import resolve_plan


@dataclass(frozen=True)
class BootstrapResult:
    """The persisted output of a successful provision."""

    client_id: str
    client_secret: str
    role_id: str
    role_name: str
    cluster: str


def _psql(
    query: str,
    *,
    db: str,
    pg_password: str,
    pg_pod: str = "postgresql-postgresql-0",
    pg_namespace: str = "dapp",
    runner: RunnerConfig | None = None,
) -> tuple[int, str, str]:
    """Run a single SQL statement against the dapp postgres via the runner."""
    inner = (
        f"PGPASSWORD={shlex.quote(pg_password)} "
        f"psql -h localhost -U postgres -d {shlex.quote(db)} -A -t -c {shlex.quote(query)}"
    )
    cmd = f"kubectl -n {pg_namespace} exec {pg_pod} -c postgresql -- bash -c {shlex.quote(inner)}"
    return run_in_runner(cmd, timeout=30, config=runner)


def _lit(value: object) -> str:
    """Render ``value`` as a safe single-quoted Postgres string literal.

    Doubling embedded single quotes is the correct escape under the default
    ``standard_conforming_strings=on``, closing the SQL-injection vector for the
    bootstrap statements (the runner's ``_psql`` already shell-quotes the whole
    query, so values are safe across both the shell and SQL layers). ``psql -c``
    has no bind-parameter channel, so this is the parameterization mechanism.
    """
    return "'" + str(value).replace("'", "''") + "'"


def provision_admin_client(
    config: ClusterConfig,
    *,
    template_client_id: str,
    template_plaintext: str,
    pg_password: str,
    role_name: str = "Administrator",
    client_name: str = "dap-cli-automation",
    client_id_override: str | None = None,
    role_id_override: str | None = None,
    plan_state_root: Path | None = None,
) -> BootstrapResult:
    """Idempotently provision the admin client; return the credentials.

    Args:
        config: Cluster to provision into.
        template_client_id: A row whose ``(secret, salt)`` will be
            cloned. The caller supplies this; the helper does NOT bake
            a default value because the right template id is install-
            specific and changing it after the fact would orphan rows.
        template_plaintext: That row's known plaintext. Must validate
            against the cloned hash for the bootstrap to succeed.
        pg_password: The ``postgres`` superuser password (read from the
            ``postgresql-postgresql`` Secret in the dapp namespace).
        role_name: Which realm role to grant. ``Administrator`` gives
            full portal+orchestrator API access; a narrower role can
            be passed if least-privilege is preferred.

    Raises:
        DapError: on any DB error or if the resulting token does not
            actually carry the requested role.
    """
    plan = resolve_plan(
        cluster_name=config.name,
        cluster_org_id=config.org_id,
        client_name=client_name,
        role_name=role_name,
        template_client_id=template_client_id,
        client_id_override=client_id_override,
        role_id_override=role_id_override,
        root=plan_state_root,
    )

    # Every interpolated value below is wrapped in _lit() (escaped SQL literal),
    # so these statements are not injectable; the trailing `# noqa: S608` marks
    # that ruff's heuristic flags the f-string-SQL shape, which is mitigated here
    # (psql -c offers no bind-parameter channel).
    rc, out, err = _psql(
        f"SELECT secret, salt FROM clients WHERE id={_lit(plan.template_client_id)}",  # noqa: S608
        db="iam_mgmt_svc",
        pg_password=pg_password,
    )
    if rc != 0 or "|" not in out:
        raise DapError(f"could not read template client row: rc={rc} {err.strip()[:200]}")
    tmpl_secret, tmpl_salt = out.strip().split("|", 1)

    statements = [
        # Role row (additive; org-scoped; no unique constraint on id alone
        # in DAP 2.0.0.1, so use a not-exists guard).
        (
            f"INSERT INTO roles (id, name, org_id, role_type, "  # noqa: S608
            f"creation_time, update_time, attributes) "
            f"SELECT {_lit(plan.role_id)}, {_lit(plan.role_name)}, {_lit(config.org_id)}, "
            f"'PORTAL', NOW(), NOW(), '{{}}'::jsonb "
            f"WHERE NOT EXISTS (SELECT 1 FROM roles WHERE id={_lit(plan.role_id)})"
        ),
        (
            f"INSERT INTO clients (id, org_id, name, secret, salt, "  # noqa: S608
            f"description, status, attributes, credentials_expiration_days, "
            f"creation_time, update_time) "
            f"SELECT {_lit(plan.client_id)}, {_lit(config.org_id)}, {_lit(client_name)}, "
            f"{_lit(tmpl_secret)}, {_lit(tmpl_salt)}, 'dap-cli automation', "
            f"'enabled', '{{}}'::jsonb, 0, NOW(), NOW() "
            f"WHERE NOT EXISTS (SELECT 1 FROM clients WHERE id={_lit(plan.client_id)})"
        ),
        (
            f"INSERT INTO client_roles (client_id, role_id, org_id) "  # noqa: S608
            f"SELECT {_lit(plan.client_id)}, {_lit(plan.role_id)}, {_lit(config.org_id)} "
            f"WHERE NOT EXISTS (SELECT 1 FROM client_roles "
            f"WHERE client_id={_lit(plan.client_id)} AND role_id={_lit(plan.role_id)})"
        ),
    ]
    for q in statements:
        rc, _, err = _psql(q, db="iam_mgmt_svc", pg_password=pg_password)
        if rc != 0:
            raise DapError(f"bootstrap SQL failed: {err.strip()[:300]}")

    tok = mint_onprem_token(
        config,
        client_id=plan.client_id,
        client_secret=template_plaintext,
    )
    if not _claim_includes_role(tok.claims, role_name):
        raise DapError(
            f"bootstrap created the client but its token claims do not include "
            f"role {role_name!r}; got roles={tok.claims.get('roles', '?')}"
        )

    return BootstrapResult(
        client_id=plan.client_id,
        client_secret=template_plaintext,
        role_id=plan.role_id,
        role_name=role_name,
        cluster=config.name,
    )


def _claim_includes_role(claims: dict, role_name: str) -> bool:
    """True if any well-known claim location contains *role_name*.

    DAP tokens vary across builds:
    - Some carry ``roles: [...]`` at the top level.
    - Others nest under ``realm_access.roles``.
    """
    roles = claims.get("roles") or claims.get("realm_access", {}).get("roles", [])
    return role_name in (roles or [])


def persist(result: BootstrapResult, *, path: Path | None = None) -> Path:
    """Persist *result* to a mode-0600 JSON file under ~/.config/dap-cli."""
    target = path or (Path.home() / ".config" / "dap-cli" / "api-client.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = (
        json.dumps(
            {
                "cluster": result.cluster,
                "client_id": result.client_id,
                "client_secret": result.client_secret,
                "role_id": result.role_id,
                "role_name": result.role_name,
            },
            indent=2,
        )
        + "\n"
    )
    # Write 0600 atomically so the client_secret never sits at looser perms
    # in the window between create and chmod. mkstemp creates 0600 in the
    # same dir; os.replace moves it into place atomically.
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(payload)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
    return target


def load_persisted(cluster_name: str, *, path: Path | None = None) -> BootstrapResult:
    """Reverse of :func:`persist`. Load the saved bootstrap.

    Raises:
        DapError: if the file is missing or for a different cluster.
    """
    target = path or (Path.home() / ".config" / "dap-cli" / "api-client.json")
    if not target.exists():
        raise DapError(f"no admin client persisted at {target}; run `dap auth bootstrap-service-account` first.")
    data = json.loads(target.read_text())
    if data.get("cluster") != cluster_name:
        raise DapError(f"persisted client is for cluster {data.get('cluster')!r}; current cluster is {cluster_name!r}.")
    return BootstrapResult(
        client_id=data["client_id"],
        client_secret=data["client_secret"],
        role_id=data["role_id"],
        role_name=data["role_name"],
        cluster=data["cluster"],
    )
