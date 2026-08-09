"""RestClient: raw Authorization header, paging, curl/dry-run preview."""

from unittest.mock import patch

import httpx
import pytest

from dap.errors import DapError
from dap.rest.client import ClientOptions, RestClient


def _factory(transport):
    orig = httpx.Client

    def make(**kw):
        kw.pop("transport", None)
        return orig(transport=transport, **kw)

    return make


def _client(handler, **opts):
    transport = httpx.MockTransport(handler)
    with patch("dap.rest.client.httpx.Client", _factory(transport)):
        return RestClient(
            "https://dap-portal.example.com",
            "raw-token-value",
            insecure=True,
            options=ClientOptions(**opts),
            emit=lambda s: captured.append(s),
        )


captured: list[str] = []


def setup_function():
    captured.clear()


def test_get_sends_raw_authorization_not_bearer():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("Authorization")
        return httpx.Response(200, json={"results": [{"name": "a"}]})

    with _client(handler) as c:
        data = c.get_json("/rest/v1/assets")
    assert seen["auth"] == "raw-token-value"  # NOT "Bearer raw-token-value"
    assert data == {"results": [{"name": "a"}]}


def test_list_all_follows_paging_next():
    pages = {
        "/rest/v1/assets": {"results": [{"name": "a"}], "paging": {"next": "/rest/v1/assets?cursor=2"}},
        "/rest/v1/assets?cursor=2": {"results": [{"name": "b"}], "paging": {"next": ""}},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        key = request.url.raw_path.decode()
        return httpx.Response(200, json=pages[key])

    with _client(handler) as c:
        items = c.list_all("/rest/v1/assets", list_key="results")
    assert [i["name"] for i in items] == ["a", "b"]


def test_curl_preview_does_not_execute():
    def handler(request):  # pragma: no cover - must not be called
        raise AssertionError("curl preview must not hit the network")

    with _client(handler, curl=True) as c:
        result = c.request("GET", "/rest/v1/assets")
    assert result is None
    assert captured and captured[0].startswith("curl ")
    assert "Authorization: $TOKEN" in captured[0]  # token masked by default


def test_dry_run_api_previews_mutation_only():
    def handler(request):  # pragma: no cover
        raise AssertionError("dry-run=api must not execute a mutation")

    with _client(handler, dry_run="api") as c:
        assert c.request("POST", "/rest/v1/assets", json_body={"name": "x"}) is None
    assert any("-X POST" in line for line in captured)


def test_error_status_raises_daperror():
    def handler(request):
        return httpx.Response(500, text="boom")

    with _client(handler) as c, pytest.raises(DapError, match="HTTP 500"):
        c.get_json("/rest/v1/assets")
