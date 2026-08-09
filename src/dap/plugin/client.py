"""HTTP + build helpers for ``dap plugin``.

The orchestrator's plugin upload endpoint takes the wagon as the raw
request body (Content-Type: application/octet-stream) and ``visibility``
as a query parameter; the orchestrator reads ``plugin.yaml`` from inside
the wagon. ``build_wagon`` runs the wagon toolchain inside a manylinux
Docker container so the produced wagon's ABI tag matches the orchestrator's
mgmtworker regardless of the developer's host architecture.
"""

from __future__ import annotations

import shutil
import subprocess
import tarfile
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from ..auth.session import Session
from ..bootstrap import BootstrapResult
from ..config import ClusterConfig
from ..errors import DapError
from ..orch_client import open_orchestrator_client

PLUGIN_POLL_SECONDS = 2
PLUGIN_POLL_TIMEOUT = 300

# manylinux base image whose cpython interpreter matches the DAP
# mgmtworker. Override via ``--container`` on the CLI or by setting
# ``DAP_PLUGIN_BUILD_IMAGE`` in the environment.
DEFAULT_BUILD_IMAGE = "quay.io/pypa/manylinux2014_x86_64"
DEFAULT_PYTHON_VERSION = "311"
DEFAULT_PLATFORM = "manylinux2014_x86_64"
DEFAULT_BUILD_PINS = (
    "wagon[dist]==1.0.3",
    "build==1.5.0",
    "setuptools==80.9.0",
    "click>=8",
)

# Directories the source tar excludes; mirrors typical Python repo hygiene.
_TAR_EXCLUDES = frozenset(
    (
        ".git",
        ".venv",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
        "build",
        ".mypy_cache",
        "node_modules",
    )
)


# --- REST surface --------------------------------------------------------


def upload_plugin(
    config: ClusterConfig,
    wagon_path: Path,
    *,
    visibility: str = "tenant",
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
    timeout: float = 600.0,
) -> dict[str, Any]:
    """POST a wagon to ``/api/v3.1/plugins``. Returns the plugin record.

    ``state`` may be ``pending``/``uploading`` on return for large wagons;
    follow with :func:`wait_plugin_uploaded` to block.
    """
    if not wagon_path.is_file():
        raise DapError(f"wagon file {wagon_path} does not exist")
    with open(wagon_path, "rb") as fh:
        archive_bytes = fh.read()
    with open_orchestrator_client(config, session=session, admin=admin, insecure=insecure, timeout=timeout) as cx:
        r = cx.post(
            "/api/v3.1/plugins",
            params={"visibility": visibility},
            content=archive_bytes,
            headers={"Content-Type": "application/octet-stream"},
        )
    if r.status_code not in (200, 201):
        raise DapError(f"plugin upload failed: HTTP {r.status_code} {r.text[:400]}")
    body = r.json()
    if isinstance(body, dict) and "items" in body and "metadata" in body:
        items = body.get("items") or []
        if not items:
            raise DapError(f"plugin upload returned empty caravan: {body}")
        return items[0]
    return body


def wait_plugin_uploaded(
    config: ClusterConfig,
    plugin_id: str,
    *,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
    timeout: float = PLUGIN_POLL_TIMEOUT,
) -> dict[str, Any]:
    """Poll ``/api/v3.1/plugins/<id>`` until ``state == uploaded``."""
    deadline = time.time() + timeout
    last_state: str | None = None
    with open_orchestrator_client(config, session=session, admin=admin, insecure=insecure, timeout=timeout) as cx:
        while time.time() < deadline:
            r = cx.get(f"/api/v3.1/plugins/{plugin_id}")
            if r.status_code == 200:
                body = r.json()
                state = body.get("state")
                if state == "uploaded":
                    return body
                if state in ("failed_uploading", "invalid"):
                    raise DapError(f"plugin upload failed: state={state} error={body.get('error') or '<unknown>'}")
                last_state = state
            time.sleep(PLUGIN_POLL_SECONDS)
    raise DapError(f"plugin {plugin_id} did not reach state=uploaded within {timeout}s (last state={last_state!r})")


def list_plugins(
    config: ClusterConfig,
    *,
    size: int = 100,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
) -> list[dict[str, Any]]:
    """GET ``/api/v3.1/plugins?_size=<n>``. Returns the items list."""
    with open_orchestrator_client(config, session=session, admin=admin, insecure=insecure) as cx:
        r = cx.get(f"/api/v3.1/plugins?_size={size}")
    if r.status_code != 200:
        raise DapError(f"plugin list failed: HTTP {r.status_code} {r.text[:300]}")
    return r.json().get("items", [])


def delete_plugin(
    config: ClusterConfig,
    plugin_id: str,
    *,
    force: bool = False,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
) -> None:
    """DELETE ``/api/v3.1/plugins/<id>``. 404 is treated as success
    (idempotent delete).
    """
    params: dict[str, str] = {"force": "true"} if force else {}
    with open_orchestrator_client(config, session=session, admin=admin, insecure=insecure) as cx:
        r = cx.delete(f"/api/v3.1/plugins/{plugin_id}", params=params)
    if r.status_code == 404:
        return
    if r.status_code not in (200, 204):
        raise DapError(f"plugin delete failed: HTTP {r.status_code} {r.text[:300]}")


# --- Wagon build (Docker-driven) -----------------------------------------


def _tar_source(source_dir: Path) -> Path:
    """Tar a plugin source dir, excluding build/VCS noise. Returns the
    temp .tar.gz path; the caller is responsible for cleanup.
    """
    if not source_dir.is_dir():
        raise DapError(f"plugin source dir {source_dir} does not exist")
    tmp = tempfile.NamedTemporaryFile(prefix="dap-plugin-", suffix=".tar.gz", delete=False)
    tmp.close()

    def _filter(info: tarfile.TarInfo) -> tarfile.TarInfo | None:
        parts = Path(info.name).parts
        if any(p in _TAR_EXCLUDES for p in parts):
            return None
        return info

    with tarfile.open(tmp.name, "w:gz") as tf:
        tf.add(source_dir, arcname=source_dir.name, filter=_filter)
    return Path(tmp.name)


def _have_docker() -> bool:
    return shutil.which("docker") is not None


def build_wagon(
    source_dir: Path,
    output_dir: Path,
    *,
    container: str = DEFAULT_BUILD_IMAGE,
    python_version: str = DEFAULT_PYTHON_VERSION,
    platform: str = DEFAULT_PLATFORM,
    build_pins: tuple[str, ...] = DEFAULT_BUILD_PINS,
    runtime: str = "docker",
    timeout: float = 1200.0,
) -> Path:
    """Build a wagon for a plugin source dir inside a manylinux container.

    The container is selected to match the DAP mgmtworker's Python ABI
    (``cp311`` / ``manylinux2014_x86_64`` by default). Override via the
    ``--container``, ``--python-version``, ``--platform`` flags or the
    ``DAP_PLUGIN_BUILD_*`` env vars.

    On a non-x86_64 host the caller must have QEMU binfmt registered
    (``docker run --privileged --rm tonistiigi/binfmt --install amd64``);
    otherwise the container fails with ``exec format error``.

    Returns the local path of the produced ``.wgn``.
    """
    if not _have_docker():
        raise DapError(
            f"`{runtime}` binary not found on PATH. Install Docker (or pass --runtime podman) to build wagons."
        )
    source_dir = source_dir.resolve()
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    stage = output_dir / f".build-{uuid.uuid4().hex[:10]}"
    stage.mkdir()
    try:
        shutil.copytree(
            source_dir, stage / source_dir.name, ignore=shutil.ignore_patterns(*_TAR_EXCLUDES), dirs_exist_ok=False
        )
        py_bin = f"/opt/python/cp{python_version}-cp{python_version}/bin"
        pins = " ".join(f'"{p}"' for p in build_pins)
        fetch_step = f"if [ -f scripts/fetch_govc.py ]; then {py_bin}/python scripts/fetch_govc.py; fi"
        build_cmd = (
            f"{py_bin}/pip install --quiet --root-user-action=ignore {pins} && "
            f"{fetch_step} && "
            f"{py_bin}/python -m wagon create . "
            f"--output-directory dist/ --format tar.gz "
            f"--pyver {python_version} "
            f"--supported-platform {platform} "
            f"--add-file plugin.yaml "
            f"--validate --force"
        )
        argv = [
            runtime,
            "run",
            "--rm",
            "-v",
            f"{stage / source_dir.name}:/work",
            "-w",
            "/work",
            container,
            "bash",
            "-c",
            build_cmd,
        ]
        proc = subprocess.run(
            argv,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            raise DapError(
                "wagon build failed (exit code "
                f"{proc.returncode}):\n"
                f"STDOUT:\n{proc.stdout.decode('utf-8', errors='replace')[-2000:]}\n"
                f"STDERR:\n{proc.stderr.decode('utf-8', errors='replace')[-2000:]}"
            )
        dist = stage / source_dir.name / "dist"
        wagons = sorted(dist.glob("*.wgn"))
        if not wagons:
            raise DapError(f"no .wgn file in {dist}")
        wagon = wagons[0]
        shutil.copy2(wagon, output_dir / wagon.name)
        plugin_yaml = stage / source_dir.name / "plugin.yaml"
        if plugin_yaml.is_file():
            shutil.copy2(plugin_yaml, output_dir / "plugin.yaml")
        return output_dir / wagon.name
    finally:
        shutil.rmtree(stage, ignore_errors=True)
