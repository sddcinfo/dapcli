"""Thin wrapper around the DAP orchestrator's secret store.

Used by the plugin's secret-bearing operations (currently only
``S3AccessKey``) so minted secrets never appear in the deployment's
``runtime_properties``. ``runtime_properties`` carries only the secret's
KEY NAME; consumers reference the value via ``{get_secret: <key>}``.

The Cloudify manager-side REST client is fetched lazily via
``cloudify.manager.get_rest_client``; tests patch the module-level
import to avoid escaping to a real orchestrator.
"""

from __future__ import annotations

import logging
from typing import Any


class SecretStoreError(RuntimeError):
    """Raised when a DAP secret operation cannot be completed safely."""


class SecretStore:
    """Idempotent create/update/delete for DAP secrets.

    The orchestrator's secret API:

    - ``client.secrets.create(key, value, visibility=...)``  -- POSTs a new
      secret; raises if the key already exists unless
      ``update_if_exists=True``.
    - ``client.secrets.update(key, value)``  -- PUTs the value.
    - ``client.secrets.delete(key)``  -- DELETEs the secret. Raises if
      missing.
    """

    def __init__(self, *, logger: logging.Logger | None = None) -> None:
        self._logger = logger

    # ------------------------------------------------------------------
    # rest-client acquisition is lazy so tests can patch it before any
    # operation runs.

    def _client(self) -> Any:
        from cloudify.manager import get_rest_client

        return get_rest_client()

    # ------------------------------------------------------------------
    # operations

    def create_or_update(
        self,
        key: str,
        value: str,
        *,
        visibility: str = "tenant",
    ) -> None:
        """Create ``key=value``; on conflict update the existing value.

        Idempotent. Never echoes the value to logs.
        """
        client = self._client()
        try:
            client.secrets.create(
                key=key,
                value=value,
                visibility=visibility,
                update_if_exists=True,
            )
            if self._logger is not None:
                self._logger.info("DAP secret '%s' upserted", key)
        except TypeError:
            # Older orchestrator client signatures do not accept
            # update_if_exists; fall back to create-then-update.
            try:
                client.secrets.create(key=key, value=value, visibility=visibility)
                if self._logger is not None:
                    self._logger.info("DAP secret '%s' created", key)
            except Exception as exc:  # noqa: BLE001  -- orchestrator raises a family
                if _is_conflict(exc):
                    client.secrets.update(key=key, value=value)
                    if self._logger is not None:
                        self._logger.info("DAP secret '%s' updated", key)
                else:
                    raise SecretStoreError(f"create_or_update failed for '{key}': {exc}") from exc

    def update(self, key: str, value: str) -> None:
        client = self._client()
        try:
            client.secrets.update(key=key, value=value)
            if self._logger is not None:
                self._logger.info("DAP secret '%s' updated", key)
        except Exception as exc:  # noqa: BLE001
            raise SecretStoreError(f"update failed for '{key}': {exc}") from exc

    def delete(self, key: str) -> None:
        """Delete; swallow not-found so retries converge."""
        client = self._client()
        try:
            client.secrets.delete(key=key)
            if self._logger is not None:
                self._logger.info("DAP secret '%s' deleted", key)
        except Exception as exc:  # noqa: BLE001
            if _is_not_found(exc):
                if self._logger is not None:
                    self._logger.info(
                        "DAP secret '%s' already absent; treating delete as success",
                        key,
                    )
                return
            raise SecretStoreError(f"delete failed for '{key}': {exc}") from exc


def _is_conflict(exc: BaseException) -> bool:
    s = str(exc).lower()
    return "already exists" in s or "conflict" in s or "409" in s


def _is_not_found(exc: BaseException) -> bool:
    s = str(exc).lower()
    return "not found" in s or "404" in s or "no such" in s
