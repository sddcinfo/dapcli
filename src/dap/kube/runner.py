"""SSH-via-runner kubectl proxy.

The operator's laptop typically has no direct network path to the
cluster's pod CIDR, so every cluster operation tunnels through an SSH
jump to the management host, then ``incus exec`` into an installation
runner VM that lives on the cluster network, then runs ``kubectl``
from there.

This module hides that chain behind a handful of helpers:

- :func:`run_in_runner`     -- execute a shell command inside the runner.
- :func:`kubectl_in_runner` -- execute a kubectl command, with proper
  argv quoting (SSH concatenates everything past the host with
  spaces, so naive list-based invocation mangles kubectl flags).
- :func:`port_forward`      -- context manager that opens
  ``kubectl port-forward`` inside the runner.
- :func:`runner_curl`       -- one-shot HTTP probe from inside the
  runner; convenience wrapper around :func:`run_in_runner`.

Configuration via env (overridden by ``dap config init``):

- ``DAP_RUNNER_SSH_HOST`` -- default ``user@mgmt.example.com``
- ``DAP_RUNNER_SSH_KEY``  -- default ``~/.ssh/id_ed25519``
- ``DAP_RUNNER_VM``       -- Incus VM name, default ``dap-runner``
"""

from __future__ import annotations

import os
import shlex
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from ..errors import DapError


@dataclass(frozen=True)
class RunnerConfig:
    """Coordinates of the install-runner VM behind an SSH jump."""

    ssh_host: str = "user@mgmt.example.com"
    ssh_key: str = "~/.ssh/id_ed25519"
    vm_name: str = "dap-runner"

    @classmethod
    def from_env(cls) -> RunnerConfig:
        return cls(
            ssh_host=os.environ.get("DAP_RUNNER_SSH_HOST", "user@mgmt.example.com"),
            ssh_key=os.environ.get("DAP_RUNNER_SSH_KEY", "~/.ssh/id_ed25519"),
            vm_name=os.environ.get("DAP_RUNNER_VM", "dap-runner"),
        )

    @property
    def expanded_key(self) -> str:
        return str(Path(self.ssh_key).expanduser())


def run_in_runner(
    shell_cmd: str,
    *,
    timeout: int = 30,
    config: RunnerConfig | None = None,
) -> tuple[int, str, str]:
    """Run *shell_cmd* inside the runner VM via SSH+incus.

    SSH concatenates everything past the host with spaces, so the bash
    payload is pre-quoted. Without this, flags like ``-n`` get parsed
    by bash itself and not by the wrapped command (a regression that
    has been observed to silently print kubectl's --help output instead
    of running the intended kubectl invocation).

    Returns ``(returncode, stdout, stderr)``. Does NOT raise on
    non-zero rc -- callers decide based on context.
    """
    cfg = config or RunnerConfig.from_env()
    remote = f"incus exec {cfg.vm_name} -- bash -lc {shlex.quote(shell_cmd)}"
    proc = subprocess.run(
        [
            "ssh",
            "-o",
            "StrictHostKeyChecking=no",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=10",
            "-i",
            cfg.expanded_key,
            cfg.ssh_host,
            remote,
        ],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return proc.returncode, proc.stdout, proc.stderr


def kubectl_in_runner(
    args: list[str],
    *,
    timeout: int = 30,
    config: RunnerConfig | None = None,
) -> tuple[int, str, str]:
    """Run ``kubectl <args>`` inside the runner. Convenience wrapper."""
    cmd = "kubectl " + " ".join(shlex.quote(a) for a in args)
    return run_in_runner(cmd, timeout=timeout, config=config)


@contextmanager
def port_forward(
    namespace: str,
    pod: str,
    local_port: int,
    remote_port: int,
    *,
    config: RunnerConfig | None = None,
) -> Iterator[int]:
    """Open ``kubectl port-forward`` inside the runner.

    Yields the local port on the *runner* (not on the operator's
    laptop). To make HTTP calls against it, route them through the
    same SSH+incus chain via :func:`runner_curl`, or call from another
    command in the same runner shell.
    """
    cfg = config or RunnerConfig.from_env()
    script = (
        f"kubectl -n {shlex.quote(namespace)} port-forward {shlex.quote(pod)} "
        f"{local_port}:{remote_port} >/tmp/dap-pf-{local_port}.log 2>&1 & PF=$!; "
        f"sleep 2; echo READY-$PF"
    )
    rc, out, err = run_in_runner(script, timeout=15, config=cfg)
    if rc != 0 or "READY-" not in out:
        raise DapError(f"port-forward failed: rc={rc} out={out!r} err={err.strip()[:200]}")
    pid = out.strip().rsplit("-", 1)[-1]
    try:
        yield local_port
    finally:
        run_in_runner(f"kill {pid} 2>/dev/null || true", timeout=5, config=cfg)


def runner_curl(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    data: str | None = None,
    timeout: int = 10,
    runner_config: RunnerConfig | None = None,
) -> tuple[int, str]:
    """One-shot curl from inside the runner. Returns (http_status, body)."""
    parts = [
        "curl",
        "-ks",
        "-X",
        method,
        shlex.quote(url),
        "-w",
        "'\\nHTTP=%{http_code}\\n'",
        "--max-time",
        str(timeout),
    ]
    for k, v in (headers or {}).items():
        parts += ["-H", shlex.quote(f"{k}: {v}")]
    if data is not None:
        parts += ["-d", shlex.quote(data)]
    rc, out, _ = run_in_runner(" ".join(parts), timeout=timeout + 5, config=runner_config)
    status = -1
    body_lines: list[str] = []
    for line in out.splitlines():
        if line.startswith("HTTP="):
            try:
                status = int(line.split("=", 1)[1].strip())
            except ValueError:
                pass
        else:
            body_lines.append(line)
    return status, "\n".join(body_lines)
