"""alerts/audit-logs dual dispatch + drift/so/vm/cluster subtree request shapes."""

from unittest.mock import patch

import httpx

from dap.rest.config import Config
from dap.rest.context import Invocation
from dap.rest.credentials import CredentialStore
from dap.rest.verbs import audit


def _factory(transport):
    orig = httpx.Client

    def make(**kw):
        kw.pop("transport", None)
        return orig(transport=transport, **kw)

    return make


def _inv(server="https://dap-portal.example.com"):
    return Invocation(
        config=Config(),
        store=CredentialStore(),
        output="json",
        server_override=server,
        token_override="raw-token",
        insecure=True,
    )


def test_alerts_portal_uses_get_with_params():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["query"] = request.url.query.decode()
        return httpx.Response(200, json={"results": [{"name": "a1"}]})

    with patch("dap.rest.client.httpx.Client", _factory(httpx.MockTransport(handler))):
        audit.alerts(_inv(), "portal", severity="CRITICAL", limit=5)
    assert seen["method"] == "GET"
    assert "severity=CRITICAL" in seen["query"] and "limit=5" in seen["query"]


def test_alerts_orchestrator_uses_post_body():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["body"] = request.content.decode()
        return httpx.Response(200, json={"results": []})

    with patch("dap.rest.client.httpx.Client", _factory(httpx.MockTransport(handler))):
        audit.alerts(_inv("https://dap-orchestrator.example.com"), "neo", severity="WARN")
    assert seen["method"] == "POST"
    assert "WARN" in seen["body"]


def test_drift_remediate_posts_resolution_mode():
    from click.testing import CliRunner

    from dap.rest.subtrees import build_drift_group

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.raw_path.decode()
        seen["body"] = request.content.decode()
        return httpx.Response(200, json={})

    grp = build_drift_group()
    with patch("dap.rest.client.httpx.Client", _factory(httpx.MockTransport(handler))):
        CliRunner().invoke(
            grp, ["remediate", "d1", "--mode", "override"], obj=_inv("https://dap-orchestrator.example.com")
        )
    assert seen["path"] == "/rest/v1/deployments/d1/drift/remediate"
    assert "override" in seen["body"]


def test_so_list_hits_service_orchestration_path():
    from click.testing import CliRunner

    from dap.rest.subtrees import build_so_group

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.raw_path.decode()
        return httpx.Response(200, json={"items": []})

    grp = build_so_group()
    with patch("dap.rest.client.httpx.Client", _factory(httpx.MockTransport(handler))):
        CliRunner().invoke(grp, ["nodes", "list"], obj=_inv())
    assert seen["path"] == "/rest/v1/service-orchestration/nodes"


def test_cluster_list_uses_endpoints_cluster_filter():
    from click.testing import CliRunner

    from dap.rest.subtrees import build_cluster_group

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.raw_path.decode()
        return httpx.Response(200, json={"results": []})

    grp = build_cluster_group()
    with patch("dap.rest.client.httpx.Client", _factory(httpx.MockTransport(handler))):
        CliRunner().invoke(grp, ["list"], obj=_inv("https://dap-orchestrator.example.com"))
    assert seen["path"] == "/rest/v1/endpoints?type=CLUSTER"
