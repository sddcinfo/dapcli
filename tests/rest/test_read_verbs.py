"""Read verbs and the generic command tree (get/describe/api-resources/explain)."""

from unittest.mock import patch

import httpx
from click.testing import CliRunner

from dap.cli import cli
from dap.rest.config import Config
from dap.rest.context import Invocation
from dap.rest.credentials import CredentialStore
from dap.rest.verbs import read


def _factory(transport):
    orig = httpx.Client

    def make(**kw):
        kw.pop("transport", None)
        return orig(transport=transport, **kw)

    return make


def _inv(output="table"):
    # full server+token override -> no contexts store needed
    return Invocation(
        config=Config(),
        store=CredentialStore(),
        output=output,
        server_override="https://dap-portal.example.com",
        token_override="raw-token",
        insecure=True,
    )


def test_get_lists_with_endpoint_path():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.raw_path.decode()
        return httpx.Response(200, json={"results": [{"name": "a"}, {"name": "b"}]})

    with patch("dap.rest.client.httpx.Client", _factory(httpx.MockTransport(handler))):
        out = read.get(_inv("name"), "portal", "assets")
    assert seen["path"] == "/rest/v1/assets"
    assert out.splitlines() == ["a", "b"]


def test_get_orchestrator_clusters_uses_default_query():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.raw_path.decode()
        return httpx.Response(200, json=[])

    with patch("dap.rest.client.httpx.Client", _factory(httpx.MockTransport(handler))):
        read.get(_inv(), "neo", "clusters")
    # clusters is an alias for the irregular endpoints?type=CLUSTER path
    assert seen["path"] == "/rest/v1/endpoints?type=CLUSTER"


def test_api_resources_is_offline_and_lists_known_types():
    out = read.api_resources(_inv(), "portal")
    assert "assets" in out and "Asset" in out


def test_explain_shows_endpoint():
    out = read.explain(_inv(), "neo", "clusters")
    assert "/rest/v1/endpoints" in out  # the irregular endpoint, not /rest/v1/clusters


def test_cli_api_resources_runs_offline():
    # no contexts store, no network: api-resources is client-baked
    result = CliRunner().invoke(cli, ["portal", "api-resources"])
    assert result.exit_code == 0
    assert "assets" in result.output


def test_cli_unknown_resource_errors_cleanly():
    result = CliRunner().invoke(cli, ["portal", "explain", "nonsense"])
    assert "unknown portal resource" in result.output
