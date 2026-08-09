"""Shared fixtures: in-process Cloudify stand-ins so the plugin imports
without cloudify-common installed.
"""

from __future__ import annotations

import sys
import types
from dataclasses import dataclass, field
from typing import Any

import pytest


class _NonRecoverable(Exception):
    pass


class _OperationRetry(Exception):
    pass


_cloudify_pkg = types.ModuleType("cloudify")
_cloudify_pkg.__path__ = []
_decorators = types.ModuleType("cloudify.decorators")
_exceptions = types.ModuleType("cloudify.exceptions")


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


@dataclass
class _Node:
    properties: dict = field(default_factory=dict)


@dataclass
class _Instance:
    runtime_properties: dict = field(default_factory=dict)
    relationships: list = field(default_factory=list)

    def update(self):
        pass


@dataclass
class _Logger:
    messages: list = field(default_factory=list)

    def info(self, msg, *a):
        self.messages.append(("info", msg % a if a else msg))

    def warning(self, msg, *a):
        self.messages.append(("warning", msg % a if a else msg))

    def error(self, msg, *a):
        self.messages.append(("error", msg % a if a else msg))


@dataclass
class FakeCtx:
    node: _Node = field(default_factory=_Node)
    instance: _Instance = field(default_factory=_Instance)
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
    def logger(self):
        return _active_ctx.logger


_cloudify_pkg.ctx = _CtxProxy()

sys.modules["cloudify"] = _cloudify_pkg
sys.modules["cloudify.decorators"] = _decorators
sys.modules["cloudify.exceptions"] = _exceptions


@pytest.fixture
def fake_ctx():
    global _active_ctx
    _active_ctx = FakeCtx()
    return _active_ctx


@dataclass
class StubRelationship:
    target: Any


@dataclass
class StubTarget:
    node: _Node
    instance: _Instance


def make_host_target(props: dict, runtime: dict | None = None) -> StubTarget:
    return StubTarget(
        node=_Node(properties=props),
        instance=_Instance(runtime_properties=runtime or {}),
    )
