"""Client-side resource registry for the generic ``/rest/v1`` command layer.

The Dell Automation Platform ships no resource-discovery endpoint, so the
catalog of resource types, their endpoint paths, and their verb sets are
carried here. Some endpoints are irregular -- e.g. ``clusters`` is served at
``/rest/v1/endpoints?type=CLUSTER`` rather than ``/rest/v1/clusters``.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Resource:
    """One resource type exposed by a DAP API component.

    ``get_path`` is the list/get endpoint relative to the component server
    (portal or the selected orchestrator outcome). ``None`` means the type is
    explain/describe-only with no list call.
    """

    name: str
    kind: str
    component: str  # "portal" | "orchestrator"
    verbs: tuple[str, ...]
    get_path: str | None = None
    shortnames: tuple[str, ...] = ()
    list_key: str | None = None  # envelope key holding the list, e.g. "results"
    default_query: str | None = None  # e.g. "type=CLUSTER" for clusters

    def matches(self, token: str) -> bool:
        return token == self.name or token == self.kind or token in self.shortnames


@dataclass(frozen=True)
class Registry:
    """An immutable index over a set of resources for one or more components."""

    resources: tuple[Resource, ...]
    _by_token: dict[tuple[str, str], Resource] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        index: dict[tuple[str, str], Resource] = {}
        for res in self.resources:
            for token in (res.name, res.kind, *res.shortnames):
                index[(res.component, token)] = res
        object.__setattr__(self, "_by_token", index)

    def for_component(self, component: str) -> tuple[Resource, ...]:
        return tuple(r for r in self.resources if r.component == component)

    def lookup(self, component: str, token: str) -> Resource | None:
        return self._by_token.get((component, token))


def load_registry() -> Registry:
    """Build the registry from the per-component catalog modules."""
    from dap.rest.resources import orchestrator, portal

    return Registry(tuple(portal.RESOURCES) + tuple(orchestrator.RESOURCES))


def resolve_resource(registry: Registry, component: str, token: str) -> Resource:
    """Look up a resource by name/kind/shortname or raise an actionable error."""
    from ..errors import DapError

    res = registry.lookup(component, token)
    if res is None:
        known = ", ".join(sorted(r.name for r in registry.for_component(component)))
        raise DapError(f"unknown {component} resource {token!r}. Known types: {known}")
    return res
