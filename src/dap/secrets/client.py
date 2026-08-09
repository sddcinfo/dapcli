"""DAP Secret store HTTP client.

The orchestrator stores secret values encrypted server-side under
``/api/v3.1/secrets/<key>``. Blueprints reference the values at
deployment-execution time via the ``{ get_secret: <key> }``
intrinsic function. The deployment record itself only stores the
secret KEY name, never the value -- so deployment inputs are safe
to inspect via the REST API or postgres dumps.

Two flags lock down the secret value's blast radius:

- ``is_hidden_value: true`` means even authenticated REST clients
  receive ``value: null`` when they GET the secret. Only the
  blueprint engine sees the plaintext during deployment evaluation.
- ``update_if_exists: true`` makes the PUT idempotent: re-running
  upsert with the same value is a no-op, with a new value rotates
  it in place.
"""

from __future__ import annotations

from typing import Any

from ..auth.session import Session
from ..bootstrap import BootstrapResult
from ..config import ClusterConfig
from ..errors import DapError
from ..orch_client import open_orchestrator_client


def upsert_secret(
    config: ClusterConfig,
    key: str,
    value: str,
    *,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
    visibility: str = "tenant",
    hidden: bool = True,
) -> dict[str, Any]:
    """Create-or-update a secret. Idempotent."""
    body = {
        "value": value,
        "visibility": visibility,
        "update_if_exists": True,
        "is_hidden_value": hidden,
    }
    with open_orchestrator_client(
        config,
        session=session,
        admin=admin,
        insecure=insecure,
    ) as cx:
        r = cx.put(f"/api/v3.1/secrets/{key}", json=body)
    if r.status_code not in (200, 201):
        raise DapError(f"upsert secret {key!r} failed: HTTP {r.status_code} {r.text[:300]}")
    return r.json()


def list_secrets(
    config: ClusterConfig,
    *,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """List keys + visibility metadata. Values are NEVER returned.

    The orchestrator's index endpoint returns only non-hidden secrets
    by default; this helper filters to the operationally interesting
    metadata so the CLI never accidentally surfaces a value, even if
    a future DAP release decides to start returning them.
    """
    with open_orchestrator_client(
        config,
        session=session,
        admin=admin,
        insecure=insecure,
    ) as cx:
        r = cx.get(f"/api/v3.1/secrets?_size={limit}")
    if r.status_code != 200:
        raise DapError(f"list secrets failed: HTTP {r.status_code} {r.text[:300]}")
    items = r.json().get("items", [])
    return [
        {
            "key": item.get("key"),
            "is_hidden_value": item.get("is_hidden_value", False),
            "visibility": item.get("visibility"),
        }
        for item in items
    ]


def get_secret_meta(
    config: ClusterConfig,
    key: str,
    *,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
) -> dict[str, Any]:
    """Return ``{key, is_hidden_value, visibility, value}`` for *key*.

    For hidden secrets, ``value`` is ``None`` (the orchestrator
    refuses to return the plaintext). Returned exactly as the
    orchestrator gave it -- the caller decides how to surface.
    """
    with open_orchestrator_client(
        config,
        session=session,
        admin=admin,
        insecure=insecure,
    ) as cx:
        r = cx.get(f"/api/v3.1/secrets/{key}")
    if r.status_code == 404:
        raise DapError(f"secret {key!r} does not exist on this cluster.")
    if r.status_code != 200:
        raise DapError(f"get secret {key!r} failed: HTTP {r.status_code} {r.text[:300]}")
    body = r.json()
    return {
        "key": body.get("key"),
        "is_hidden_value": body.get("is_hidden_value", False),
        "visibility": body.get("visibility"),
        "value": body.get("value"),
    }


def delete_secret(
    config: ClusterConfig,
    key: str,
    *,
    session: Session | None = None,
    admin: BootstrapResult | None = None,
    insecure: bool = True,
) -> None:
    """DELETE the secret. No-op if absent (404 swallowed)."""
    with open_orchestrator_client(
        config,
        session=session,
        admin=admin,
        insecure=insecure,
    ) as cx:
        r = cx.delete(f"/api/v3.1/secrets/{key}")
    if r.status_code == 404:
        return
    if r.status_code not in (200, 204):
        raise DapError(f"delete secret {key!r} failed: HTTP {r.status_code} {r.text[:300]}")
