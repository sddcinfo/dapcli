"""OneFS Platform-API (PAPI) client.

OneFS does not accept HTTP basic auth on real endpoints. Every request
must travel through a session whose ``isicsrf`` cookie is echoed back as
the ``X-CSRF-Token`` header, with a matching ``Referer``. This module
encapsulates that dance plus a single retry on 401 (the session cookie
ages out silently after the cluster's idle timeout).

Credentials are accepted in a ``ClusterConnection`` dataclass and never
appear in argv, environment, or unredacted log output.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

import httpx


class PapiError(RuntimeError):
    """Non-2xx PAPI response. Carries the AEC_* error code if present."""

    def __init__(self, status: int, code: str, message: str, path: str):
        self.status = status
        self.code = code
        self.message = message
        self.path = path
        super().__init__(f"PAPI {status} {code} on {path}: {message}")


@dataclass(frozen=True)
class ClusterConnection:
    host: str
    user: str
    password: str
    verify_tls: bool = True
    ca_bundle: str | None = None
    port: int = 8080


class PapiClient:
    """Session-managed HTTPS client for the OneFS PAPI.

    Usage::

        with PapiClient(conn, logger=ctx.logger) as papi:
            nodes = papi.get("/platform/3/cluster/nodes")
    """

    _SESSION_PATH = "/session/1/session"

    def __init__(
        self,
        conn: ClusterConnection,
        *,
        logger: logging.Logger | None = None,
        timeout: float = 30.0,
    ) -> None:
        self._conn = conn
        self._logger = logger
        self._timeout = timeout
        self._client: httpx.Client | None = None
        if not conn.verify_tls and conn.ca_bundle is None and logger is not None:
            logger.warning(
                "TLS verification disabled for PowerScale host %s. "
                "Pin trust with ca_bundle in production.",
                conn.host,
            )

    # ------------------------------------------------------------------
    # context manager surface

    def __enter__(self) -> PapiClient:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    # ------------------------------------------------------------------
    # session lifecycle

    @property
    def base_url(self) -> str:
        return f"https://{self._conn.host}:{self._conn.port}"

    def _new_client(self) -> httpx.Client:
        verify: bool | str = self._conn.verify_tls
        if self._conn.verify_tls and self._conn.ca_bundle:
            verify = self._conn.ca_bundle
        return httpx.Client(
            base_url=self.base_url,
            verify=verify,
            timeout=self._timeout,
            http2=False,
        )

    def _login(self, client: httpx.Client) -> None:
        r = client.post(
            self._SESSION_PATH,
            json={
                "username": self._conn.user,
                "password": self._conn.password,
                "services": ["platform"],
            },
        )
        if r.status_code != 201:
            raise PapiError(
                r.status_code,
                "AUTH_FAILED",
                self._redact(_brief(r)),
                self._SESSION_PATH,
            )
        csrf = client.cookies.get("isicsrf")
        if not csrf:
            raise PapiError(
                r.status_code,
                "AUTH_NO_CSRF",
                "session response carried no isicsrf cookie",
                self._SESSION_PATH,
            )
        client.headers["X-CSRF-Token"] = csrf
        client.headers["Referer"] = self.base_url

    def _ensure_session(self, *, force: bool = False) -> httpx.Client:
        if force and self._client is not None:
            self._client.close()
            self._client = None
        if self._client is None:
            client = self._new_client()
            self._login(client)
            self._client = client
        return self._client

    # ------------------------------------------------------------------
    # request surface

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        params: dict | None = None,
        timeout: float | None = None,
        expect_status: tuple[int, ...] | None = None,
        raw_response: bool = False,
    ) -> Any:
        """Execute a single PAPI request with one 401 reauth retry.

        Returns the parsed JSON body for 2xx responses (or None for 204).
        Raises :class:`PapiError` for everything else, with the AEC_*
        code extracted when available.

        Pass ``expect_status`` to whitelist non-2xx codes that should be
        returned as ``None`` instead of raising (e.g. ``(404,)`` for
        delete operations).
        """
        client = self._ensure_session()
        r = self._send(client, method, path, json_body, params, timeout)
        if r.status_code == 401:
            client = self._ensure_session(force=True)
            r = self._send(client, method, path, json_body, params, timeout)
        return self._handle_response(r, path, expect_status, raw_response)

    def get(self, path: str, **kw) -> Any:
        return self.request("GET", path, **kw)

    def post(self, path: str, **kw) -> Any:
        return self.request("POST", path, **kw)

    def put(self, path: str, **kw) -> Any:
        return self.request("PUT", path, **kw)

    def delete(self, path: str, **kw) -> Any:
        # Delete callers conventionally tolerate 404; surface it via
        # expect_status so callers opt in.
        return self.request("DELETE", path, **kw)

    def _send(
        self,
        client: httpx.Client,
        method: str,
        path: str,
        json_body: Any,
        params: dict | None,
        timeout: float | None,
    ) -> httpx.Response:
        kwargs: dict[str, Any] = {}
        if json_body is not None:
            kwargs["json"] = json_body
        if params is not None:
            kwargs["params"] = params
        if timeout is not None:
            kwargs["timeout"] = timeout
        return client.request(method, path, **kwargs)

    def _handle_response(
        self,
        r: httpx.Response,
        path: str,
        expect_status: tuple[int, ...] | None,
        raw_response: bool,
    ) -> Any:
        if r.status_code < 300:
            if raw_response:
                return r
            if r.status_code == 204 or not r.content:
                return None
            try:
                return r.json()
            except json.JSONDecodeError:
                return r.text
        if expect_status and r.status_code in expect_status:
            return None
        code, message = _extract_aec(r)
        raise PapiError(r.status_code, code, self._redact(message), path)

    # ------------------------------------------------------------------
    # safety

    def _redact(self, s: str | None) -> str:
        if not s:
            return ""
        pw = self._conn.password or ""
        if pw and pw in s:
            s = s.replace(pw, "[redacted]")
        return s


def _brief(r: httpx.Response) -> str:
    body = r.text or ""
    return body[:400]


def _extract_aec(r: httpx.Response) -> tuple[str, str]:
    """OneFS error envelopes carry ``{errors: [{code, message}, ...]}``."""
    try:
        body = r.json()
    except json.JSONDecodeError:
        return ("HTTP_ERROR", r.text[:400] or f"HTTP {r.status_code}")
    if isinstance(body, dict):
        errors = body.get("errors")
        if isinstance(errors, list) and errors:
            first = errors[0]
            if isinstance(first, dict):
                return (
                    str(first.get("code") or "PAPI_ERROR"),
                    str(first.get("message") or ""),
                )
    return ("PAPI_ERROR", json.dumps(body)[:400])
