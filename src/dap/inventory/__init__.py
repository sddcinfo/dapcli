"""Redfish endpoint inventory public surface."""

from __future__ import annotations

from .client import list_endpoints, onboard_bmc
from .models import BmcEndpoint

__all__ = ["BmcEndpoint", "list_endpoints", "onboard_bmc"]
