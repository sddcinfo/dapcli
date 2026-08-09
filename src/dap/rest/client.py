"""HTTP client for the generic ``/rest/v1`` command layer.

One :class:`RestClient` targets one component server (portal or the selected
orchestrator outcome). It attaches the bearer as a raw ``Authorization`` header
(DAP does not use the ``Bearer`` scheme on these endpoints), follows cursor
pagination, and honours request-preview flags:

- ``--curl`` prints the equivalent ``curl`` for any verb instead of executing.
- ``--dry-run=client`` validates a mutation locally without calling the API.
- ``--dry-run=api`` prints a mutation's request without executing it.

Read verbs ignore ``--dry-run`` (matching the reference CLI); ``--curl`` applies
to reads too.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass

import httpx

from ..errors import DapError

MUTATING = {"POST", "PUT", "PATCH", "DELETE"}


@dataclass
class ClientOptions:
    curl: bool = False
    dry_run: str = "none"  # none | client | api
    include_token: bool = False
    timeout: float = 30.0


class RestClient:
    def __init__(
        self,
        server: str,
        token: str,
        *,
        insecure: bool = False,
        ca_bundle: str | None = None,
        options: ClientOptions | None = None,
        emit=print,
    ) -> None:
        self.server = server.rstrip("/")
        self.token = token
        self.options = options or ClientOptions()
        self._emit = emit
        verify: bool | str = (ca_bundle or True) if not insecure else False
        self._insecure = insecure
        self._cx = httpx.Client(base_url=self.server, verify=verify, timeout=self.options.timeout)

    def __enter__(self) -> RestClient:
        return self

    def __exit__(self, *exc) -> None:
        self._cx.close()

    # -- request preview -----------------------------------------------------
    def _render_curl(self, method: str, path: str, body: str | None) -> str:
        token = self.token if self.options.include_token else "$TOKEN"
        parts = ["curl"]
        if method != "GET":
            parts += ["-X", method]
        parts.append(shlex.quote(f"{self.server}{path}"))
        parts += ["-H", shlex.quote("Accept: application/json")]
        parts += ["-H", shlex.quote(f"Authorization: {token}")]
        if body is not None:
            parts += ["-H", shlex.quote("Content-Type: application/json")]
            parts += ["-d", shlex.quote(body)]
        if self._insecure:
            parts.append("--insecure")
        return " ".join(parts)

    def _preview_only(self, method: str) -> bool:
        if self.options.curl:
            return True
        if method in MUTATING and self.options.dry_run in ("client", "api"):
            return True
        return False

    # -- core request --------------------------------------------------------
    def request(self, method: str, path: str, *, params=None, json_body=None) -> httpx.Response | None:
        body_text = None
        if json_body is not None:
            import json as _json

            body_text = _json.dumps(json_body)
        if self._preview_only(method):
            if self.options.curl or self.options.dry_run == "api":
                self._emit(self._render_curl(method, path, body_text))
            elif self.options.dry_run == "client":
                self._emit(f"(dry-run client) validated {method} {path}")
            return None
        try:
            resp = self._cx.request(method, path, params=params, json=json_body, headers={"Authorization": self.token})
        except httpx.HTTPError as e:
            raise DapError(f"{method} {path} failed: {e}") from e
        if resp.status_code == 401:
            raise DapError(f"{method} {path}: 401 unauthorized (token expired or insufficient role).")
        if resp.status_code >= 400:
            raise DapError(f"{method} {path}: HTTP {resp.status_code} {resp.text[:400]}")
        return resp

    def get_json(self, path: str, *, params=None):
        resp = self.request("GET", path, params=params)
        if resp is None:
            return None
        if not resp.content:
            return None
        return resp.json()

    def list_all(self, path: str, *, list_key: str | None, params=None, limit_pages: int = 50):
        """Return a flat list of items, following cursor pagination."""
        items: list = []
        next_path: str | None = path
        page = 0
        while next_path and page < limit_pages:
            data = self.get_json(next_path, params=params if page == 0 else None)
            if data is None:
                break
            chunk = data.get(list_key, []) if (list_key and isinstance(data, dict)) else data
            if isinstance(chunk, list):
                items.extend(chunk)
            else:
                return chunk  # singleton/object resource
            nxt = (data.get("paging") or {}).get("next") if isinstance(data, dict) else None
            next_path = nxt or None
            page += 1
        return items
