"""Session persistence for the primary login path.

After ``dap auth login`` completes an OIDC code-flow against the
portal, the resulting session cookies are written to
``~/.config/dap-cli/session-<cluster>.json`` (mode 0600). Every
subsequent ``dap`` command rehydrates those cookies into an
``httpx.Client`` so the operator does not re-authenticate per call.

Full cookie attributes (domain, path, expires, secure, http-only)
are preserved -- the portal session cookies are domain-scoped to
the portal host, and the orchestrator-side cookies may be scoped to
the orchestrator host. Saving only ``(name, value)`` strips the
domain attribute and httpx ends up sending portal cookies to the
orchestrator (and vice versa), which the relevant nginx filters
will then reject.

The portal session is short-lived (typically 1-2 hours). When a
command hits ``401`` from the orchestrator, the caller should surface
"session expired -- run `dap auth login` again" rather than silently
reauthenticating, so the operator stays in control of when
credentials are entered.
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from ..errors import DapError


@dataclass(frozen=True)
class Session:
    """A persisted portal session, with full cookie attributes."""

    cluster_name: str
    portal_url: str
    cookies: list[dict[str, Any]] = field(default_factory=list)

    def attach(self, client: httpx.Client) -> None:
        """Load this session's cookies into *client* with full attributes."""
        for cd in self.cookies:
            cookie = http.cookiejar.Cookie(
                version=cd.get("version", 0),
                name=cd["name"],
                value=cd["value"],
                port=cd.get("port"),
                port_specified=bool(cd.get("port")),
                domain=cd.get("domain", ""),
                domain_specified=bool(cd.get("domain")),
                domain_initial_dot=cd.get("domain", "").startswith("."),
                path=cd.get("path", "/"),
                path_specified=True,
                secure=cd.get("secure", False),
                expires=cd.get("expires"),
                discard=cd.get("discard", False),
                comment=cd.get("comment"),
                comment_url=cd.get("comment_url"),
                rest=cd.get("rest", {}),
                rfc2109=cd.get("rfc2109", False),
            )
            client.cookies.jar.set_cookie(cookie)


def _serialise_cookies(cookies: httpx.Cookies) -> list[dict[str, Any]]:
    """Snapshot every cookie in *cookies* with the attributes required to round-trip."""
    out: list[dict[str, Any]] = []
    for cookie in cookies.jar:
        out.append(
            {
                "name": cookie.name,
                "value": cookie.value,
                "domain": cookie.domain,
                "path": cookie.path,
                "secure": cookie.secure,
                "expires": cookie.expires,
                "port": cookie.port,
                "discard": cookie.discard,
                "version": cookie.version,
                "rest": dict(cookie._rest) if hasattr(cookie, "_rest") else {},
                "rfc2109": cookie.rfc2109,
            }
        )
    return out


def build_session(cluster_name: str, portal_url: str, cookies: httpx.Cookies) -> Session:
    """Convert a live httpx.Cookies into a :class:`Session`."""
    return Session(
        cluster_name=cluster_name,
        portal_url=portal_url,
        cookies=_serialise_cookies(cookies),
    )


def session_path(cluster_name: str, *, root: Path | None = None) -> Path:
    base = root if root is not None else Path.home() / ".config" / "dap-cli"
    return base / f"session-{cluster_name}.json"


def _write_private(target: Path, payload: str) -> None:
    """Write *payload* to *target* with mode 0600, no world-readable window.

    ``tempfile.mkstemp`` creates the temp file 0600 in the same directory,
    so the secret content is never visible at looser perms; ``os.replace``
    then moves it into place atomically.
    """
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(payload)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def save_session(session: Session, *, root: Path | None = None) -> Path:
    target = session_path(session.cluster_name, root=root)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = (
        json.dumps(
            {
                "cluster_name": session.cluster_name,
                "portal_url": session.portal_url,
                "cookies": session.cookies,
            },
            indent=2,
        )
        + "\n"
    )
    _write_private(target, payload)
    return target


def load_session(cluster_name: str, *, root: Path | None = None) -> Session:
    target = session_path(cluster_name, root=root)
    if not target.exists():
        raise DapError(f"no session for cluster {cluster_name!r}. Run `dap auth login` first.")
    data = json.loads(target.read_text())
    return Session(
        cluster_name=data["cluster_name"],
        portal_url=data["portal_url"],
        cookies=data.get("cookies", []),
    )
