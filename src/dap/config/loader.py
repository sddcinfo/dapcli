"""Cluster + credential configuration loading.

The CLI reads its config from ``~/.config/dap-cli/config.json`` by
default. The file documents which cluster to talk to (portal URL,
orchestrator URL, Keycloak realm UUID). ``dap config init`` writes
this file.

All credentials are loaded via the resolver chain:

1. Environment variable (``DAP_ADMIN_PASSWORD``, ``DAP_API_CLIENT_SECRET``, ...).
2. An age-encrypted bundle if ``DAP_CREDS_AGE_FILE`` and
   ``DAP_AGE_IDENTITY`` are both set in the environment.

If none of the resolver steps yields the requested key, the helper
raises :class:`dap.errors.DapError` with an actionable hint that tells
the operator which environment variable to set.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from ..errors import DapError

DEFAULT_CONFIG_PATH = Path.home() / ".config" / "dap-cli" / "config.json"


@dataclass(frozen=True)
class ClusterConfig:
    """One cluster's reachability + identity info.

    Attributes:
        name: Short identifier (used as a directory key for state files).
        portal_url: ``https://dap-portal.example.com`` -- admin UI + OIDC.
        orchestrator_url: ``https://dap-orchestrator.example.com`` -- REST API.
        realm: Keycloak realm UUID for the customer org.
        org_id: iam-mgmt-svc / portal-side org UUID (usually equal to realm).
        ca_bundle: Optional path to a PEM bundle if the portal uses a
            private CA. ``None`` means use system default plus the
            optional ``--insecure`` flag at call sites.
    """

    name: str
    portal_url: str
    orchestrator_url: str
    realm: str
    org_id: str
    ca_bundle: str | None = None

    @property
    def keycloak_auth_url(self) -> str:
        return f"{self.portal_url}/auth/realms/{self.realm}/protocol/openid-connect/auth"

    @property
    def keycloak_token_url(self) -> str:
        return f"{self.portal_url}/auth/realms/{self.realm}/protocol/openid-connect/token"

    @property
    def onprem_token_url(self) -> str:
        return f"{self.portal_url}/api/v1/oidc/token"


def load_config(path: Path | None = None) -> ClusterConfig:
    """Load the configured cluster.

    Raises:
        DapError: if the config file is missing or malformed.
    """
    path = path or DEFAULT_CONFIG_PATH
    if not path.exists():
        raise DapError(f"No config at {path}. Run `dap config init --portal <url> --realm <uuid>` first.")
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError as e:
        raise DapError(f"config at {path} is not valid JSON: {e}") from e
    try:
        return ClusterConfig(
            name=data["name"],
            portal_url=data["portal_url"].rstrip("/"),
            orchestrator_url=data["orchestrator_url"].rstrip("/"),
            realm=data["realm"],
            org_id=data.get("org_id", data["realm"]),
            ca_bundle=data.get("ca_bundle"),
        )
    except KeyError as e:
        raise DapError(f"config at {path} missing required key: {e}") from e


def get_credential(key: str, *, hint: str = "") -> str:
    """Resolve *key* from the environment then the age-encrypted bundle.

    Args:
        key: Credential name (e.g. ``DAP_ADMIN_PASSWORD``).
        hint: Extra text appended to the not-found error -- a place to
            point the operator at the right setup command.

    Raises:
        DapError: if no source has the credential.
    """
    if env_val := os.environ.get(key):
        return env_val
    age_file = os.environ.get("DAP_CREDS_AGE_FILE")
    age_identity = os.environ.get("DAP_AGE_IDENTITY")
    if age_file and age_identity and Path(age_file).exists() and Path(age_identity).exists():
        try:
            out = subprocess.check_output(
                ["age", "-d", "-i", age_identity, age_file],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=10,
            )
            for line in out.splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    if k.strip() == key:
                        return v.strip()
        except subprocess.SubprocessError:
            pass
    msg = f"credential {key} not found in environment or age store."
    if hint:
        msg += f" {hint}"
    raise DapError(msg)
