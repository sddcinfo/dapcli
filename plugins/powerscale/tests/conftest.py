"""Shared fixtures: in-process Cloudify stand-ins so the plugin imports
without ``cloudify-common`` installed.

Extends the ESXi plugin's fake-ctx pattern with a ``cloudify.manager``
shim so secret-bearing operations can be tested without a real DAP
orchestrator.
"""

from __future__ import annotations

import sys
import types
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import MagicMock

import pytest


class _NonRecoverable(Exception):
    pass


class _OperationRetry(Exception):
    pass


_cloudify_pkg = types.ModuleType("cloudify")
_cloudify_pkg.__path__ = []
_decorators = types.ModuleType("cloudify.decorators")
_exceptions = types.ModuleType("cloudify.exceptions")
_manager = types.ModuleType("cloudify.manager")


def _operation(fn=None, **_):
    if fn is None:
        return lambda f: f
    return fn


def _workflow(fn=None, **_):
    if fn is None:
        return lambda f: f
    return fn


_decorators.operation = _operation
_decorators.workflow = _workflow
_exceptions.NonRecoverableError = _NonRecoverable
_exceptions.OperationRetry = _OperationRetry


_rest_client_mock = MagicMock()


def _get_rest_client():
    return _rest_client_mock


_manager.get_rest_client = _get_rest_client


@dataclass
class _Node:
    properties: dict = field(default_factory=dict)


@dataclass
class _Instance:
    id: str = "instance-stub"
    runtime_properties: dict = field(default_factory=dict)
    relationships: list = field(default_factory=list)

    def update(self):
        pass


@dataclass
class _Deployment:
    id: str = "deployment-stub"


@dataclass
class _Logger:
    messages: list = field(default_factory=list)

    def info(self, msg, *a):
        self.messages.append(("info", msg % a if a else msg))

    def warning(self, msg, *a):
        self.messages.append(("warning", msg % a if a else msg))

    def error(self, msg, *a):
        self.messages.append(("error", msg % a if a else msg))

    def debug(self, msg, *a):
        self.messages.append(("debug", msg % a if a else msg))


@dataclass
class FakeCtx:
    node: _Node = field(default_factory=_Node)
    instance: _Instance = field(default_factory=_Instance)
    deployment: _Deployment = field(default_factory=_Deployment)
    logger: _Logger = field(default_factory=_Logger)


_active_ctx = FakeCtx()


class _CtxProxy:
    @property
    def node(self):
        return _active_ctx.node

    @property
    def instance(self):
        return _active_ctx.instance

    @property
    def deployment(self):
        return _active_ctx.deployment

    @property
    def logger(self):
        return _active_ctx.logger


_cloudify_pkg.ctx = _CtxProxy()

sys.modules["cloudify"] = _cloudify_pkg
sys.modules["cloudify.decorators"] = _decorators
sys.modules["cloudify.exceptions"] = _exceptions
sys.modules["cloudify.manager"] = _manager


@pytest.fixture
def fake_ctx():
    global _active_ctx
    _active_ctx = FakeCtx()
    return _active_ctx


@pytest.fixture
def rest_client():
    """Reset the get_rest_client mock between tests."""
    _rest_client_mock.reset_mock(return_value=True, side_effect=True)
    return _rest_client_mock


@dataclass
class StubRelationship:
    target: Any
    type: str = "cloudify.relationships.connected_to"


@dataclass
class StubTarget:
    node: _Node
    instance: _Instance


def make_cluster_target(
    host: str = "192.0.2.10",
    user: str = "admin",
    password: str = "lab-password",
    verify_tls: bool = True,
    runtime: dict | None = None,
) -> StubTarget:
    return StubTarget(
        node=_Node(
            properties={
                "host": host,
                "user": user,
                "password": password,
                "verify_tls": verify_tls,
            }
        ),
        instance=_Instance(runtime_properties=runtime or {}),
    )


def make_user_target(username: str, runtime: dict | None = None) -> StubTarget:
    rp = {"username": username}
    if runtime:
        rp.update(runtime)
    return StubTarget(
        node=_Node(properties={"username": username}),
        instance=_Instance(runtime_properties=rp),
    )


def make_zone_target(name: str = "System") -> StubTarget:
    return StubTarget(
        node=_Node(properties={"name": name}),
        instance=_Instance(runtime_properties={"zone_name": name}),
    )
