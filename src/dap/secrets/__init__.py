"""DAP Secret store public surface."""

from __future__ import annotations

from .client import (
    delete_secret,
    get_secret_meta,
    list_secrets,
    upsert_secret,
)

__all__ = [
    "delete_secret",
    "get_secret_meta",
    "list_secrets",
    "upsert_secret",
]
