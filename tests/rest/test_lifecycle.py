"""Lifecycle verbs: action, wait, diff, edit."""

from unittest.mock import patch

import httpx

from dap.rest.config import Config
from dap.rest.context import Invocation
from dap.rest.credentials import CredentialStore
from dap.rest.verbs import lifecycle, meta, observe


def _factory(transport):
    orig = httpx.Client

    def make(**kw):
        kw.pop("transport", None)
        return orig(transport=transport, **kw)

    return make


def _inv(**kw):
    return Invocation(
        config=Config(),
        store=CredentialStore(),
        server_override="https://dap-orchestrator.example.com",
        token_override="raw-token",
        insecure=True,
        **kw,
    )


def test_action_posts_to_action_subpath():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.raw_path.decode()
        return httpx.Response(200, json={})

    with patch("dap.rest.client.httpx.Client", _factory(httpx.MockTransport(handler))):
        out = lifecycle.action(_inv(), "neo", "endpoints", "ep1", "reboot")
    assert seen["method"] == "POST"
    assert seen["path"] == "/rest/v1/endpoints/ep1/reboot"
    assert "invoked" in out


def test_wait_returns_when_condition_met():
    def handler(request):
        return httpx.Response(200, json={"state": "completed"})

    with patch("dap.rest.client.httpx.Client", _factory(httpx.MockTransport(handler))):
        out = lifecycle.wait(_inv(), "neo", "deployments", "d1", condition="condition=completed", sleep=lambda s: None)
    assert "met condition" in out


def test_wait_times_out():
    def handler(request):
        return httpx.Response(200, json={"state": "running"})

    with patch("dap.rest.client.httpx.Client", _factory(httpx.MockTransport(handler))):
        out = lifecycle.wait(
            _inv(), "neo", "deployments", "d1", condition="condition=completed", timeout=4, sleep=lambda s: None
        )
    assert "timed out" in out


def test_diff_shows_changed_field(tmp_path):
    f = tmp_path / "m.yaml"
    f.write_text("name: d1\ndescription: new\n")

    def handler(request):
        return httpx.Response(200, json={"name": "d1", "description": "old", "last_modified": "2026"})

    with patch("dap.rest.client.httpx.Client", _factory(httpx.MockTransport(handler))):
        out = lifecycle.diff(_inv(), "neo", "deployments", filename=str(f))
    assert "-description: old" in out and "+description: new" in out
    assert "last_modified" not in out  # server field excluded


def test_edit_patches_when_changed():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json={"name": "d1", "description": "old"})
        return httpx.Response(200, json={})

    def fake_editor(argv, check):
        from pathlib import Path

        Path(argv[1]).write_text("description: changed\nname: d1\n")

    with patch("dap.rest.client.httpx.Client", _factory(httpx.MockTransport(handler))):
        out = lifecycle.edit(_inv(), "neo", "deployments", "d1", editor="x", run=fake_editor)
    assert seen == ["GET", "PATCH"]
    assert "edited" in out


def test_logs_renders_subcollection():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.raw_path.decode() == "/rest/v1/deployments/d1/logs"
        return httpx.Response(200, json={"results": ["line one", "line two"]})

    with patch("dap.rest.client.httpx.Client", _factory(httpx.MockTransport(handler))):
        out = observe.logs(_inv(), "neo", "deployments", "d1")
    assert "line one" in out


def test_tag_posts_tags():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.raw_path.decode() == "/rest/v1/endpoints/ep1/tags"
        return httpx.Response(200, json={})

    with patch("dap.rest.client.httpx.Client", _factory(httpx.MockTransport(handler))):
        out = meta.tag(_inv(), "neo", "endpoints", "ep1", ("env=prod",))
    assert "tagged" in out
