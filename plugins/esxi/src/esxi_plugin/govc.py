"""Subprocess wrapper around the vendored ``govc`` binary.

Credentials are passed through environment variables (``GOVC_USERNAME``,
``GOVC_PASSWORD``); never on argv, never embedded in the URL. ``-json``
is inserted right after the subcommand so govc's CLI parser sees it
before any positional argument.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
from dataclasses import dataclass

try:
    from importlib.resources import files

    def resource_filename(pkg: str, name: str) -> str:
        return str(files(pkg).joinpath(name))
except ImportError:  # pragma: no cover
    from pkg_resources import resource_filename  # type: ignore[no-redef]


class GovcError(RuntimeError):
    """Non-zero govc exit. ``stderr`` is captured and redacted."""

    def __init__(self, returncode: int, argv: list[str], stderr: str):
        self.returncode = returncode
        self.argv = argv
        self.stderr = stderr
        super().__init__(
            f"govc {argv[0] if argv else '<?>'} exited {returncode}: {stderr.strip()[:400]}"
        )


@dataclass(frozen=True)
class HostConnection:
    host: str
    user: str
    password: str
    verify_tls: bool = True
    ca_bundle: str | None = None
    thumbprint: str | None = None


class GovcClient:
    """Build env and invoke govc with a fixed argv shape."""

    DATACENTER = "ha-datacenter"

    def __init__(self, conn: HostConnection, logger=None) -> None:
        self._conn = conn
        self._logger = logger
        self._binary: str | None = None
        if not conn.verify_tls and not (conn.ca_bundle or conn.thumbprint) and logger is not None:
            logger.warning(
                "TLS verification disabled for ESXi host %s. "
                "Prefer ca_bundle or thumbprint for pinned trust.",
                conn.host,
            )

    def _binary_path(self) -> str:
        if self._binary is None:
            path = resource_filename("esxi_plugin", "bin/govc")
            mode = os.stat(path).st_mode
            if not mode & stat.S_IXUSR:
                os.chmod(path, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            self._binary = path
        return self._binary

    def _env(self) -> dict[str, str]:
        env = os.environ.copy()
        env["GOVC_URL"] = f"https://{self._conn.host}/sdk"
        env["GOVC_USERNAME"] = self._conn.user
        env["GOVC_PASSWORD"] = self._conn.password
        env["GOVC_DATACENTER"] = self.DATACENTER
        if self._conn.verify_tls:
            env["GOVC_INSECURE"] = "false"
            if self._conn.ca_bundle:
                env["GOVC_TLS_CA_CERTS"] = self._conn.ca_bundle
            if self._conn.thumbprint:
                env["GOVC_TLS_KNOWN_HOSTS"] = self._conn.thumbprint
        else:
            env["GOVC_INSECURE"] = "true"
        return env

    def run(
        self,
        *args: str,
        json_out: bool = False,
        stdin: bytes | None = None,
        check: bool = True,
        timeout: float = 600.0,
    ) -> str | dict | list:
        """Invoke govc. Returns parsed JSON when ``json_out=True``, else stdout."""
        # govc's CLI parser stops at the first positional; insert ``-json``
        # right after the subcommand so flags precede positional args.
        argv = [self._binary_path(), *args]
        if json_out and "-json" not in args:
            argv.insert(2, "-json")
        proc = subprocess.run(
            argv,
            env=self._env(),
            input=stdin,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        stderr = _redact(proc.stderr.decode("utf-8", errors="replace"), self._conn)
        if proc.returncode != 0 and check:
            raise GovcError(proc.returncode, list(args), stderr)
        stdout = proc.stdout.decode("utf-8", errors="replace")
        if json_out and stdout.strip():
            try:
                return json.loads(stdout)
            except json.JSONDecodeError as e:
                raise GovcError(
                    proc.returncode,
                    list(args),
                    f"could not parse govc JSON output: {e}",
                ) from e
        return stdout


def _redact(s: str, conn: HostConnection) -> str:
    if not s or not conn.password:
        return s
    return s.replace(conn.password, "[redacted]")
