"""Admin-client bootstrap public surface."""

from __future__ import annotations

from .service_account import (
    BootstrapResult,
    load_persisted,
    persist,
    provision_admin_client,
)

__all__ = [
    "BootstrapResult",
    "load_persisted",
    "persist",
    "provision_admin_client",
]
