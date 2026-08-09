"""Write verbs: create/apply/patch/delete, body parsing, apply fallback."""

from unittest.mock import patch

import httpx
import pytest

from dap.rest.config import Config
from dap.rest.context import Invocation
from dap.rest.credentials import CredentialStore
from dap.rest.verbs import write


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
        server_override="https://dap-portal.example.com",
        token_override="raw-token",
        insecure=True,
        **kw,
    )


def test_parse_set_builds_body():
    assert write.parse_set(("a=1", "b=two")) == {"a": "1", "b": "two"}
    with pytest.raises(ValueError):
        write.parse_set(("bad",))


def test_load_manifests_multidoc(tmp_path):
    f = tmp_path / "m.yaml"
    f.write_text("name: a\n---\nname: b\n")
    assert [d["name"] for d in write.load_manifests(str(f))] == ["a", "b"]


def test_create_posts_to_resource_path():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.raw_path.decode()
        return httpx.Response(201, json={"id": "new-1"})

    with patch("dap.rest.client.httpx.Client", _factory(httpx.MockTransport(handler))):
        out = write.create(_inv(), "portal", "assets", set_pairs=("name=x",))
    assert seen["method"] == "POST" and seen["path"] == "/rest/v1/assets"
    assert "created" in out


def test_delete_issues_delete_per_name():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.raw_path.decode()))
        return httpx.Response(204)

    with patch("dap.rest.client.httpx.Client", _factory(httpx.MockTransport(handler))):
        out = write.delete(_inv(), "portal", "assets", ("a", "b"))
    assert calls == [("DELETE", "/rest/v1/assets/a"), ("DELETE", "/rest/v1/assets/b")]
    assert out.count("deleted") == 2


def test_apply_patches_then_falls_back_to_create():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.method)
        if request.method == "PATCH":
            return httpx.Response(404, text="absent")
        return httpx.Response(201, json={"id": "x"})

    import tempfile

    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
        f.write("name: x\n")
        path = f.name
    with patch("dap.rest.client.httpx.Client", _factory(httpx.MockTransport(handler))):
        out = write.apply(_inv(), "portal", "assets", filename=path)
    assert seen == ["PATCH", "POST"]  # patch 404 -> create
    assert "applied" in out


def test_create_curl_preview_does_not_execute():
    def handler(request):  # pragma: no cover
        raise AssertionError("curl must not execute")

    with patch("dap.rest.client.httpx.Client", _factory(httpx.MockTransport(handler))):
        write.create(_inv(curl=True), "portal", "assets", set_pairs=("name=x",))
