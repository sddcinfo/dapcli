"""kubectl-style configuration for the generic ``/rest/v1`` command layer.

The model mirrors the Go CLI it replaces: a set of *clusters* (servers + TLS),
*users* (non-secret credential metadata), and *contexts* (bindings of a portal
cluster/user and an orchestrator cluster/user plus the selected outcome). A
context can split the portal and orchestrator bindings because a DAP install
exposes two API servers that share one OIDC issuer.

Non-secret data lives in ``~/.config/dap-cli/contexts.json``. Secret material
(bearer tokens, client secrets) never lands here -- it is held separately at
mode 0600 by :mod:`dap.rest.credentials`. The legacy task-oriented commands
keep their own ``config.json`` untouched; this store is additive.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..errors import DapError

DEFAULT_STORE_PATH = Path.home() / ".config" / "dap-cli" / "contexts.json"
SCHEMA_VERSION = 1
OUTCOMES = ("neo", "dpc", "ai")


@dataclass(frozen=True)
class Cluster:
    name: str
    server: str
    insecure_skip_tls_verify: bool = False
    ca_bundle: str | None = None
    proxy_url: str | None = None


@dataclass(frozen=True)
class User:
    """Non-secret credential metadata. Secrets live in the credential store."""

    name: str
    client_id: str | None = None
    tenant_id: str | None = None
    grant_type: str = "client_credentials"


@dataclass(frozen=True)
class Context:
    name: str
    portal_cluster: str | None = None
    portal_user: str | None = None
    orchestrator_cluster: str | None = None
    orchestrator_user: str | None = None
    outcome: str = "neo"
    namespace: str | None = None


@dataclass
class Config:
    """The full contexts store: clusters, users, contexts, current pointer."""

    clusters: list[Cluster] = field(default_factory=list)
    users: list[User] = field(default_factory=list)
    contexts: list[Context] = field(default_factory=list)
    current_context: str | None = None

    # -- lookups -------------------------------------------------------------
    def cluster(self, name: str | None) -> Cluster | None:
        return next((c for c in self.clusters if c.name == name), None)

    def user(self, name: str | None) -> User | None:
        return next((u for u in self.users if u.name == name), None)

    def context(self, name: str | None) -> Context | None:
        return next((c for c in self.contexts if c.name == name), None)

    def active(self) -> Context | None:
        return self.context(self.current_context)

    # -- mutation (upsert by name) ------------------------------------------
    def upsert_cluster(self, cluster: Cluster) -> None:
        self.clusters = [c for c in self.clusters if c.name != cluster.name] + [cluster]

    def upsert_user(self, user: User) -> None:
        self.users = [u for u in self.users if u.name != user.name] + [user]

    def upsert_context(self, context: Context) -> None:
        self.contexts = [c for c in self.contexts if c.name != context.name] + [context]


def _load_list(raw: list, cls):
    return [cls(**item) for item in raw]


def load_config(path: Path | None = None) -> Config:
    """Load the contexts store, or an empty one if the file is absent."""
    path = path or DEFAULT_STORE_PATH
    if not path.exists():
        return Config()
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError as e:
        raise DapError(f"contexts store at {path} is not valid JSON: {e}") from e
    return Config(
        clusters=_load_list(data.get("clusters", []), Cluster),
        users=_load_list(data.get("users", []), User),
        contexts=_load_list(data.get("contexts", []), Context),
        current_context=data.get("current_context"),
    )


def save_config(config: Config, path: Path | None = None) -> Path:
    """Persist the contexts store (non-secret; mode 0644 is fine)."""
    path = path or DEFAULT_STORE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schemaVersion": SCHEMA_VERSION,
        "clusters": [asdict(c) for c in config.clusters],
        "users": [asdict(u) for u in config.users],
        "contexts": [asdict(c) for c in config.contexts],
        "current_context": config.current_context,
    }
    path.write_text(json.dumps(payload, indent=2) + "\n")
    return path


@dataclass(frozen=True)
class Binding:
    """The resolved (cluster, user) a component should talk to for a context."""

    component: str  # "portal" | "orchestrator"
    cluster: Cluster
    user: User
    outcome: str
    namespace: str | None


def resolve_binding(config: Config, component: str, *, context_name: str | None = None) -> Binding:
    """Resolve the cluster+user a *component* uses under the active context.

    Raises DapError (never returns an ambiguous binding) so a caller can never
    silently hit the wrong server or run as the wrong user.
    """
    ctx = config.context(context_name) if context_name else config.active()
    if ctx is None:
        raise DapError("no current context. Run `dap config use-context <name>` (or `dap config set-context`).")
    if component == "portal":
        cluster_name, user_name = ctx.portal_cluster, ctx.portal_user
    elif component == "orchestrator":
        cluster_name, user_name = ctx.orchestrator_cluster, ctx.orchestrator_user
    else:
        raise DapError(f"unknown component {component!r} (expected 'portal' or 'orchestrator').")
    cluster = config.cluster(cluster_name)
    user = config.user(user_name)
    if cluster is None or user is None:
        raise DapError(
            f"context {ctx.name!r} has no resolvable {component} binding "
            f"(cluster={cluster_name!r}, user={user_name!r}). Fix with `dap config set-context`."
        )
    return Binding(component=component, cluster=cluster, user=user, outcome=ctx.outcome, namespace=ctx.namespace)
