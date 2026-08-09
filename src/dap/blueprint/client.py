"""HTTP calls against the orchestrator's ``/api/v3.1/*`` surface.

Function set is intentionally minimal -- everything needed to drive
the standard "upload, deploy, run install, watch the result" loop
from a script. Each call uses :func:`open_orchestrator_client` so
the auth contract (``Cookie: session.id``, never ``Authorization:
Bearer``) is enforced in one place.

The blueprint engine surface has six load-bearing contracts that
took an evening of probing to discover, all locked in by tests in
``tests/test_blueprint_client.py``:

1. **Multipart upload with TWO fields**: ``params`` (JSON form
   field with ``application_file_name`` + ``visibility``) AND
   ``blueprint_archive`` (file). Anything else 422s or 400s.
2. **Tar must root at the source-dir name** (Cloudify wants a
   single top-level directory; flat tars get rejected with
   "main blueprint file not found").
3. **Blueprint upload is async**: returns immediately with
   ``state: uploading``; poll for ``state: uploaded`` before
   creating a deployment.
4. **Deployment creation is also async**: the orchestrator kicks
   off ``create_deployment_environment`` automatically; subsequent
   ``execute(install)`` calls 409 if create_dep_env is still
   running.
5. **Long cold-start**: a fresh deployment provisions an
   ansible-core venv + galaxy collections inside mgmtworker on
   first install. Cold takes 8-15 minutes; subsequent runs 30-90s.
   The default ``wait_execution`` timeout is 1800s.
6. **runtime_properties may carry secrets**: dump them through
   :func:`redact_runtime_properties` before printing.
"""

from __future__ import annotations

import json
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any

from ..auth.session import Session
from ..bootstrap import BootstrapResult
from ..config import ClusterConfig
from ..errors import DapError
from ..orch_client import open_orchestrator_client

POLL_SECONDS = 5
DEFAULT_EXEC_TIMEOUT = 1800
DEFAULT_UPLOAD_TIMEOUT = 600
DEFAULT_DEPLOY_TIMEOUT = 600

_REDACT_KEY_HINTS = (
    "password",
    "secret",
    "token",
    "credential",
    "private_key",
    "api_key",
    "auth",
)


def redact_runtime_properties(obj: Any) -> Any:
    """Walk *obj* and replace values under secret-looking keys with
    ``<redacted>``. Recurses through dicts and lists.

    The orchestrator's ``sensitive_keys`` mechanism masks values in
    execution logs but NOT in the ``GET /api/v3.1/node-instances``
    response. Defence-in-depth at the CLI boundary so stray secrets
    do not land in operator scrollback.
    """
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            lk = str(k).lower()
            if any(h in lk for h in _REDACT_KEY_HINTS):
                out[k] = "<redacted>"
            else:
                out[k] = redact_runtime_properties(v)
        return out
    if isinstance(obj, list):
        return [redact_runtime_properties(x) for x in obj]
    return obj


def _tar_blueprint(src_dir: Path) -> Path:
    """Tar+gzip *src_dir* to a temp file. Tar is rooted at the
    source-dir's name so the orchestrator extracts into a single
    top-level directory.

    Returns the path to the temp file. Caller is responsible for
    unlinking it.
    """
    if not src_dir.is_dir():
        raise DapError(f"blueprint source dir {src_dir} does not exist")
    tmp = tempfile.NamedTemporaryFile(prefix=f"{src_dir.name}-", suffix=".tar.gz", delete=False)
    tmp.close()
    with tarfile.open(tmp.name, "w:gz") as tf:
        tf.add(src_dir, arcname=src_dir.name)
    return Path(tmp.name)


def upload_blueprint(
    config: ClusterConfig,
    source_dir: Path,
    blueprint_id: str,
    main_file_name: str,
    *,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
    poll_timeout: float = DEFAULT_UPLOAD_TIMEOUT,
) -> dict[str, Any]:
    """Tar *source_dir* and PUT it as a multipart upload. Polls for
    ``state: uploaded`` before returning.

    The multipart shape is non-negotiable: the orchestrator validates
    a ``params`` JSON form field AND a ``blueprint_archive`` file
    part. Other field names (``archive``, ``file``, ``resource``,
    ``content``) 400 with archive-missing. Anything other than
    multipart 422s with "Validation error on field: params".
    """
    params_payload = json.dumps(
        {
            "application_file_name": main_file_name,
            "visibility": "tenant",
        }
    )
    tar_path = _tar_blueprint(source_dir)
    try:
        with open(tar_path, "rb") as fh:
            archive_bytes = fh.read()
        files = [
            ("params", (None, params_payload, "application/json")),
            ("blueprint_archive", (tar_path.name, archive_bytes, "application/octet-stream")),
        ]
        with open_orchestrator_client(
            config,
            session=session,
            admin=admin,
            insecure=insecure,
            timeout=poll_timeout,
        ) as cx:
            r = cx.put(f"/api/v3.1/blueprints/{blueprint_id}", files=files)
            if r.status_code not in (200, 201):
                raise DapError(f"blueprint upload failed: HTTP {r.status_code} {r.text[:400]}")
            return wait_blueprint_uploaded(
                config,
                blueprint_id,
                session=session,
                admin=admin,
                insecure=insecure,
                timeout=poll_timeout,
            )
    finally:
        tar_path.unlink(missing_ok=True)


def wait_blueprint_uploaded(
    config: ClusterConfig,
    blueprint_id: str,
    *,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
    timeout: float = DEFAULT_UPLOAD_TIMEOUT,
) -> dict[str, Any]:
    """Poll ``/api/v3.1/blueprints/<id>`` until ``state == uploaded``.

    Raises on ``failed_uploading`` / ``invalid`` with the parse
    error included.
    """
    deadline = time.time() + timeout
    last_state: str | None = None
    with open_orchestrator_client(
        config,
        session=session,
        admin=admin,
        insecure=insecure,
    ) as cx:
        while time.time() < deadline:
            r = cx.get(f"/api/v3.1/blueprints/{blueprint_id}")
            if r.status_code == 200:
                body = r.json()
                state = body.get("state")
                if state == "uploaded":
                    return body
                if state in ("failed_uploading", "invalid"):
                    raise DapError(
                        f"blueprint upload failed: state={state} "
                        f"error={body.get('error') or body.get('error_traceback') or '<unknown>'}"
                    )
                last_state = state
            time.sleep(POLL_SECONDS)
    raise DapError(
        f"blueprint {blueprint_id} did not reach state=uploaded within {timeout}s (last state={last_state!r})"
    )


def list_blueprints(
    config: ClusterConfig,
    *,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """GET ``/api/v3.1/blueprints?_size=<limit>``."""
    with open_orchestrator_client(
        config,
        session=session,
        admin=admin,
        insecure=insecure,
    ) as cx:
        r = cx.get(f"/api/v3.1/blueprints?_size={limit}")
    if r.status_code != 200:
        raise DapError(f"list blueprints failed: HTTP {r.status_code} {r.text[:300]}")
    return r.json().get("items", [])


def delete_blueprint(
    config: ClusterConfig,
    blueprint_id: str,
    *,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
    force: bool = False,
) -> None:
    """DELETE ``/api/v3.1/blueprints/<id>``. ``force=True`` removes
    even if deployments still exist.
    """
    url = f"/api/v3.1/blueprints/{blueprint_id}"
    if force:
        url += "?force=true"
    with open_orchestrator_client(
        config,
        session=session,
        admin=admin,
        insecure=insecure,
    ) as cx:
        r = cx.delete(url)
    if r.status_code not in (200, 204):
        raise DapError(f"delete blueprint {blueprint_id!r} failed: HTTP {r.status_code} {r.text[:300]}")


def create_deployment(
    config: ClusterConfig,
    deployment_id: str,
    blueprint_id: str,
    inputs: dict[str, Any],
    *,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
    wait: bool = True,
    timeout: float = DEFAULT_DEPLOY_TIMEOUT,
) -> dict[str, Any]:
    """PUT ``/api/v3.1/deployments/<id>``, then (by default) poll
    ``create_deployment_environment`` until terminated. Without that
    wait, subsequent ``execute_workflow`` calls 409 with the env
    creation still in flight.
    """
    body = {
        "blueprint_id": blueprint_id,
        "inputs": inputs,
        "visibility": "tenant",
    }
    with open_orchestrator_client(
        config,
        session=session,
        admin=admin,
        insecure=insecure,
    ) as cx:
        r = cx.put(f"/api/v3.1/deployments/{deployment_id}", json=body)
    if r.status_code not in (200, 201):
        raise DapError(f"create deployment {deployment_id!r} failed: HTTP {r.status_code} {r.text[:400]}")
    if wait:
        wait_deployment_created(
            config,
            deployment_id,
            session=session,
            admin=admin,
            insecure=insecure,
            timeout=timeout,
        )
    return r.json() if r.text else {"id": deployment_id}


def wait_deployment_created(
    config: ClusterConfig,
    deployment_id: str,
    *,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
    timeout: float = DEFAULT_DEPLOY_TIMEOUT,
) -> None:
    """Poll the most recent ``create_deployment_environment`` execution
    for *deployment_id* until terminated.
    """
    deadline = time.time() + timeout
    with open_orchestrator_client(
        config,
        session=session,
        admin=admin,
        insecure=insecure,
    ) as cx:
        while time.time() < deadline:
            r = cx.get(
                "/api/v3.1/executions",
                params={
                    "deployment_id": deployment_id,
                    "workflow_id": "create_deployment_environment",
                    "_sort": "-created_at",
                    "_size": 1,
                },
            )
            if r.status_code == 200:
                items = r.json().get("items", [])
                if items:
                    status = items[0].get("status")
                    if status == "terminated":
                        return
                    if status in ("failed", "cancelled"):
                        raise DapError(
                            "create_deployment_environment for "
                            f"{deployment_id} ended in {status}: "
                            f"{items[0].get('error_message') or '<no message>'}"
                        )
            time.sleep(POLL_SECONDS)
    raise DapError(f"create_deployment_environment for {deployment_id} did not terminate within {timeout}s")


def execute_workflow(
    config: ClusterConfig,
    deployment_id: str,
    workflow_id: str,
    parameters: dict[str, Any] | None = None,
    *,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
    force: bool = False,
) -> dict[str, Any]:
    """POST ``/api/v3.1/executions`` and return the execution record."""
    body: dict[str, Any] = {
        "deployment_id": deployment_id,
        "workflow_id": workflow_id,
        "force": force,
    }
    if parameters is not None:
        body["parameters"] = parameters
    with open_orchestrator_client(
        config,
        session=session,
        admin=admin,
        insecure=insecure,
    ) as cx:
        r = cx.post("/api/v3.1/executions", json=body)
    if r.status_code not in (200, 201):
        raise DapError(
            f"start workflow {workflow_id!r} on {deployment_id!r} failed: HTTP {r.status_code} {r.text[:400]}"
        )
    return r.json()


def wait_execution(
    config: ClusterConfig,
    execution_id: str,
    *,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
    timeout: float = DEFAULT_EXEC_TIMEOUT,
) -> dict[str, Any]:
    """Poll ``/api/v3.1/executions/<id>`` until terminated/failed/cancelled."""
    deadline = time.time() + timeout
    with open_orchestrator_client(
        config,
        session=session,
        admin=admin,
        insecure=insecure,
    ) as cx:
        while time.time() < deadline:
            r = cx.get(f"/api/v3.1/executions/{execution_id}")
            if r.status_code != 200:
                raise DapError(f"execution status check failed: HTTP {r.status_code} {r.text[:300]}")
            body = r.json()
            status = body.get("status")
            if status == "terminated":
                return body
            if status in ("failed", "cancelled"):
                raise DapError(
                    f"execution {execution_id} ended in {status}: {body.get('error_message') or '<no message>'}"
                )
            time.sleep(POLL_SECONDS)
    raise DapError(f"execution {execution_id} did not terminate within {timeout}s")


def latest_execution(
    config: ClusterConfig,
    deployment_id: str,
    *,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
    workflow_id: str | None = None,
) -> dict[str, Any] | None:
    """Return the most recent execution for *deployment_id*.

    Powers ``dap blueprint logs <deployment-id>`` so operators do not
    have to memorise an execution UUID. ``workflow_id`` optionally
    filters by workflow name (e.g. ``install``).
    """
    params: dict[str, Any] = {
        "deployment_id": deployment_id,
        "_sort": "-created_at",
        "_size": 1,
    }
    if workflow_id is not None:
        params["workflow_id"] = workflow_id
    with open_orchestrator_client(
        config,
        session=session,
        admin=admin,
        insecure=insecure,
    ) as cx:
        r = cx.get("/api/v3.1/executions", params=params)
    if r.status_code != 200:
        raise DapError(f"executions query failed: HTTP {r.status_code} {r.text[:300]}")
    items = r.json().get("items", [])
    return items[0] if items else None


def fetch_events(
    config: ClusterConfig,
    execution_id: str,
    *,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
    size: int = 200,
) -> list[dict[str, Any]]:
    """GET ``/api/v3.1/events?execution_id=<id>``."""
    with open_orchestrator_client(
        config,
        session=session,
        admin=admin,
        insecure=insecure,
    ) as cx:
        r = cx.get(
            "/api/v3.1/events",
            params={"execution_id": execution_id, "_size": size},
        )
    if r.status_code != 200:
        raise DapError(f"events fetch failed: HTTP {r.status_code} {r.text[:300]}")
    return r.json().get("items", [])


def fetch_runtime_properties(
    config: ClusterConfig,
    deployment_id: str,
    *,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
) -> list[dict[str, Any]]:
    """Return node_instances for the deployment (with runtime properties)."""
    with open_orchestrator_client(
        config,
        session=session,
        admin=admin,
        insecure=insecure,
    ) as cx:
        r = cx.get(
            "/api/v3.1/node-instances",
            params={"deployment_id": deployment_id, "_size": 100},
        )
    if r.status_code != 200:
        raise DapError(f"node-instances fetch failed: HTTP {r.status_code} {r.text[:300]}")
    return r.json().get("items", [])
