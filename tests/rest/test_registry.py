"""Registry catalog is well-formed and preserves the expected endpoint paths."""

from dataclasses import FrozenInstanceError

import pytest

from dap.rest.registry import Registry, Resource, load_registry


@pytest.fixture(scope="module")
def registry() -> Registry:
    return load_registry()


def test_catalog_counts(registry):
    assert len(registry.for_component("portal")) == 27
    assert len(registry.for_component("orchestrator")) == 44
    assert len(registry.resources) == 71


def test_lookup_by_name_kind_and_shortname(registry):
    by_name = registry.lookup("portal", "assets")
    assert by_name is not None
    assert by_name is registry.lookup("portal", "Asset")  # by kind
    bp = registry.lookup("orchestrator", "bp")  # by shortname
    assert bp is not None and bp.name == "blueprints"


def test_lookup_is_component_scoped(registry):
    # both planes expose "certificates"; lookups must not cross components
    assert registry.lookup("portal", "certificates").component == "portal"
    assert registry.lookup("orchestrator", "certificates").component == "orchestrator"
    assert registry.lookup("portal", "deployments") is None  # orchestrator-only


@pytest.mark.parametrize(
    "component,name,expected_path,expected_query",
    [
        # irregular endpoints that differ from a naive /rest/v1/<name>
        ("portal", "roles", "/rest/v1/iam/roles", None),
        ("portal", "users", "/rest/v1/iam/users", None),
        ("portal", "offers", "/rest/v2/offers", None),
        ("orchestrator", "clusters", "/rest/v1/endpoints", "type=CLUSTER"),
        ("orchestrator", "client-ips", "/rest/v1/system-config/client-ip", None),
        ("orchestrator", "catalog-blueprints", "/rest/v1/catalog/blueprints", None),
    ],
)
def test_irregular_paths(registry, component, name, expected_path, expected_query):
    res = registry.lookup(component, name)
    assert res is not None
    assert res.get_path == expected_path
    assert res.default_query == expected_query


def test_no_duplicate_tokens_within_component(registry):
    seen: dict[tuple[str, str], str] = {}
    for res in registry.resources:
        for token in (res.name, res.kind, *res.shortnames):
            key = (res.component, token)
            assert key not in seen, f"duplicate token {key}: {seen.get(key)} vs {res.name}"
            seen[key] = res.name


def test_gettable_resources_have_a_path(registry):
    # Every gettable resource carries an endpoint path, except search resources
    # whose `get` requires a query body and thus makes no plain list call
    # (a bare `get searches` issues no request).
    needs_query = {"searches"}
    missing = [
        f"{res.component}/{res.name}"
        for res in registry.resources
        if "get" in res.verbs and not res.get_path and res.name not in needs_query
    ]
    assert not missing, f"gettable resources with no get_path: {missing}"


def test_resource_is_frozen():
    res = Resource(name="x", kind="X", component="portal", verbs=("get",))
    with pytest.raises(FrozenInstanceError):
        res.name = "y"  # frozen dataclass
