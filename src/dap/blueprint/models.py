"""Dataclasses for blueprint / deployment / execution records.

The orchestrator returns JSON dicts; these dataclasses are optional
type-safe wrappers for callers that prefer attribute access. Not
required by the client functions, which work with plain dicts.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Blueprint:
    """Subset of fields returned by ``/api/v3.1/blueprints/<id>``."""

    id: str
    state: str
    main_file_name: str
    visibility: str
    plan: dict[str, Any]

    @classmethod
    def from_api(cls, body: dict[str, Any]) -> Blueprint:
        return cls(
            id=body.get("id", ""),
            state=body.get("state", ""),
            main_file_name=body.get("main_file_name", ""),
            visibility=body.get("visibility", ""),
            plan=body.get("plan") or {},
        )


@dataclass(frozen=True)
class Deployment:
    """Subset of fields returned by ``/api/v3.1/deployments/<id>``."""

    id: str
    blueprint_id: str
    inputs: dict[str, Any]
    visibility: str

    @classmethod
    def from_api(cls, body: dict[str, Any]) -> Deployment:
        return cls(
            id=body.get("id", ""),
            blueprint_id=body.get("blueprint_id", ""),
            inputs=body.get("inputs") or {},
            visibility=body.get("visibility", ""),
        )


@dataclass(frozen=True)
class Execution:
    """Subset of fields returned by ``/api/v3.1/executions/<id>``."""

    id: str
    workflow_id: str
    deployment_id: str
    status: str
    error_message: str | None

    @classmethod
    def from_api(cls, body: dict[str, Any]) -> Execution:
        return cls(
            id=body.get("id", ""),
            workflow_id=body.get("workflow_id", ""),
            deployment_id=body.get("deployment_id", ""),
            status=body.get("status", ""),
            error_message=body.get("error_message"),
        )
