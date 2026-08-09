"""Secret store for the generic command layer.

Bearer tokens and OAuth2 client secrets are kept out of the non-secret
contexts store and written here at mode 0600, keyed by user name. Writes are
atomic (``O_CREAT | O_EXCL`` to a temp file then ``rename``) so there is never
a window where the secret file is world-readable.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_CREDENTIALS_PATH = Path.home() / ".config" / "dap-cli" / "credentials.json"


@dataclass(frozen=True)
class Secret:
    """Secret material for one user."""

    token: str | None = None
    client_secret: str | None = None


def _atomic_write_0600(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    # remove any stale temp so O_EXCL does not trip on a previous crash
    try:
        tmp.unlink()
    except FileNotFoundError:
        pass
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        os.write(fd, text.encode())
    finally:
        os.close(fd)
    os.replace(tmp, path)
    path.chmod(0o600)


class CredentialStore:
    """Load/save per-user secrets at mode 0600."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or DEFAULT_CREDENTIALS_PATH

    def _read(self) -> dict[str, dict[str, str]]:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text())

    def get(self, user: str) -> Secret:
        raw = self._read().get(user, {})
        return Secret(token=raw.get("token"), client_secret=raw.get("client_secret"))

    def set(self, user: str, *, token: str | None = None, client_secret: str | None = None) -> None:
        data = self._read()
        entry = data.get(user, {})
        if token is not None:
            entry["token"] = token
        if client_secret is not None:
            entry["client_secret"] = client_secret
        data[user] = entry
        _atomic_write_0600(self.path, json.dumps(data, indent=2) + "\n")

    def clear(self, user: str, *, key: str | None = None) -> None:
        data = self._read()
        if user not in data:
            return
        if key is None:
            del data[user]
        else:
            data[user].pop(key, None)
        _atomic_write_0600(self.path, json.dumps(data, indent=2) + "\n")
