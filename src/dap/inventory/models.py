"""Data models for inventory endpoints."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BmcEndpoint:
    """A Redfish-speaking baseboard management controller.

    ``vendor`` is a free-text label surfaced in the orchestrator
    inventory UI. Any value is accepted; common ones are ``Dell``,
    ``Supermicro``, ``HPE``, and ``Lenovo``. The orchestrator does
    not validate the field against a vocabulary.
    """

    hostname: str
    ip: str
    username: str
    password: str
    vendor: str
    model: str | None = None
    serial_number: str | None = None
    tags: tuple[str, ...] = ()
