"""Tests for the PAPI auth+request adapter.

Uses ``httpx.MockTransport`` so requests never hit the network. The
fixtures replay the live cluster's ``201`` + ``isicsrf`` cookie shape
captured during validation, ensuring the session+CSRF dance matches
real OneFS responses.
"""

from __future__ import annotations

import pytest

pytest.importorskip("powerscale_plugin", reason="powerscale_plugin not installed")

import json

import httpx
import pytest

from powerscale_plugin.papi import ClusterConnection, PapiClient, PapiError

CONN = ClusterConnection(
    host="192.0.2.10",
    user="admin",
    password="hunter2",
    verify_tls=False,
)


def _session_response(request: httpx.Request) -> httpx.Response:
    """Mimic OneFS POST /session/1/session → 201 + Set-Cookie isicsrf."""
    body = json.loads(request.content.decode())
    if body.get("username") != "admin" or body.get("password") != "hunter2":
        return httpx.Response(
            401,
            json={"errors": [{"code": "AEC_AUTH_FAILED", "message": "no"}]},
        )
    return httpx.Response(
        201,
        json={"username": "admin", "services": ["platform"]},
        headers=[
            ("set-cookie", "isicsrf=abc123; Path=/; HttpOnly"),
            ("set-cookie", "isisessid=session-token; Path=/; HttpOnly"),
        ],
    )


def make_papi(handler):
    """Wire a PapiClient around a single MockTransport handler."""
    transport = httpx.MockTransport(handler)

    def patched_new_client(self):
        return httpx.Client(
            base_url=self.base_url,
            transport=transport,
            verify=False,
            timeout=5.0,
            http2=False,
        )

    PapiClient._new_client = patched_new_client  # type: ignore[assignment]
    return PapiClient(CONN)


def test_session_dance_sets_csrf_and_referer():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/session/1/session":
            return _session_response(request)
        captured["csrf"] = request.headers.get("X-CSRF-Token")
        captured["referer"] = request.headers.get("Referer")
        return httpx.Response(200, json={"name": "psf"})

    papi = make_papi(handler)
    body = papi.get("/platform/3/cluster/identity")
    assert body == {"name": "psf"}
    assert captured["csrf"] == "abc123"
    assert captured["referer"] == "https://192.0.2.10:8080"


def test_aec_not_found_raises_papierror_with_code():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/session/1/session":
            return _session_response(request)
        return httpx.Response(
            404,
            json={"errors": [{"code": "AEC_NOT_FOUND", "message": "Path not found."}]},
        )

    papi = make_papi(handler)
    with pytest.raises(PapiError) as exc:
        papi.get("/platform/15/auth/users/missing")
    assert exc.value.code == "AEC_NOT_FOUND"
    assert exc.value.status == 404


def test_401_triggers_one_reauth_retry():
    state = {"calls": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/session/1/session":
            return _session_response(request)
        state["calls"] += 1
        if state["calls"] == 1:
            return httpx.Response(
                401,
                json={"errors": [{"code": "AEC_AUTH_REQUIRED", "message": "no"}]},
            )
        return httpx.Response(200, json={"ok": True})

    papi = make_papi(handler)
    body = papi.get("/platform/3/cluster/identity")
    assert body == {"ok": True}
    assert state["calls"] == 2


def test_expect_status_swallows_404():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/session/1/session":
            return _session_response(request)
        return httpx.Response(
            404,
            json={"errors": [{"code": "AEC_NOT_FOUND", "message": "Path not found."}]},
        )

    papi = make_papi(handler)
    assert papi.delete("/platform/14/quota/quotas/missing", expect_status=(404,)) is None


def test_204_returns_none():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/session/1/session":
            return _session_response(request)
        return httpx.Response(204)

    papi = make_papi(handler)
    assert papi.delete("/platform/16/protocols/s3/keys/foo") is None


def test_redact_strips_password_from_error_messages():
    def handler(request: httpx.Request) -> httpx.Response:
        # The session response must carry the password verbatim
        if request.url.path == "/session/1/session":
            return httpx.Response(
                500,
                text="Internal error: refused password hunter2 for admin",
            )
        return httpx.Response(200, json={})

    papi = make_papi(handler)
    with pytest.raises(PapiError) as exc:
        papi.get("/platform/3/cluster/identity")
    assert "hunter2" not in str(exc.value)
    assert "[redacted]" in str(exc.value)


def test_session_failure_raises_auth_failed():
    def handler(request: httpx.Request) -> httpx.Response:
        # Always 401 on session -- never successfully authenticate
        return httpx.Response(401, text="nope")

    papi = make_papi(handler)
    with pytest.raises(PapiError) as exc:
        papi.get("/platform/3/cluster/identity")
    assert exc.value.code == "AUTH_FAILED"
    assert exc.value.status == 401


def test_session_without_csrf_cookie_raises_explicit_error():
    def handler(request: httpx.Request) -> httpx.Response:
        # Return 201 but no isicsrf cookie -- would silently break later
        return httpx.Response(201, json={})

    papi = make_papi(handler)
    with pytest.raises(PapiError) as exc:
        papi.get("/platform/3/cluster/identity")
    assert exc.value.code == "AUTH_NO_CSRF"
