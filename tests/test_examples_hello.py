"""Regression guards for `examples/hello/`. Hermetic; no network."""

from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_DIR = REPO_ROOT / "examples" / "hello"


def test_blueprint_is_ascii_only() -> None:
    """The DAP blueprint parser rejects non-ASCII bytes with
    `illegal characters in line: N, column: M`. Locked in for all
    shipped example blueprints.
    """
    data = (EXAMPLE_DIR / "blueprint.yaml").read_bytes()
    bad = [(i, b) for i, b in enumerate(data) if b > 0x7F]
    assert not bad, f"blueprint contains non-ASCII bytes at offsets {bad[:5]}"


def test_blueprint_declares_dell_nodes_root_inline() -> None:
    """The ansible-plugin's Executor derives from dell.nodes.Root,
    but the plugin yaml does not define the base type. Without the
    inline stub the upload fails with `Missing definition for type
    'dell.nodes.Root'`.
    """
    text = (EXAMPLE_DIR / "blueprint.yaml").read_text()
    assert "dell.nodes.Root: {}" in text


def test_blueprint_wires_lifecycle_to_dell_tasks() -> None:
    """Without these bindings, the standard install workflow logs
    `Node instance started (nothing to do)` and never runs the
    playbook (verified live, 2026-05-20).
    """
    text = (EXAMPLE_DIR / "blueprint.yaml").read_text()
    assert "cloudify.interfaces.lifecycle" in text
    assert "ansible.plugins_ansible.tasks.precreate" in text
    assert "ansible.plugins_ansible.tasks.run" in text
    assert "ansible.plugins_ansible.tasks.store_facts" in text
    assert "ansible.plugins_ansible.tasks.cleanup" in text


def test_blueprint_enables_store_facts_as_node_property() -> None:
    """Regression guard for the 2026-05-20 live trial: the ansible
    plugin's store_facts task reads
    `{get_property: [SELF, store_facts]}` at execution time, so the
    flag MUST live as a node property -- not as an operation input.
    The node property defaults to False, so omitting it leaves the
    cacheable fact stranded inside the playbook venv instead of
    surfacing it in the deployment's runtime_properties.
    """
    doc = yaml.safe_load((EXAMPLE_DIR / "blueprint.yaml").read_text())
    node = doc["node_templates"]["hello"]
    assert node["properties"].get("store_facts") is True, (
        "node template MUST carry `store_facts: true` in its "
        "`properties` block, or the cacheable fact never reaches "
        "runtime_properties on the REST surface"
    )


def test_blueprint_uses_dsl_1_5() -> None:
    """nativeedge-plugin uses `item_type:` (DSL 1.4+); blueprint
    parsing rejects older DSL versions if any imported plugin uses
    the newer features.
    """
    doc = yaml.safe_load((EXAMPLE_DIR / "blueprint.yaml").read_text())
    assert doc["tosca_definitions_version"] == "cloudify_dsl_1_5"


def test_playbook_writes_cacheable_fact() -> None:
    """The deployment's runtime_properties contract: `set_fact ...
    cacheable: true` is what makes a fact visible to the
    orchestrator's store_facts poststart op. Without it the fact
    lives only inside the playbook run.
    """
    text = (EXAMPLE_DIR / "playbook.yaml").read_text()
    assert "set_fact:" in text
    assert "dap_hello_greeting:" in text
    assert "cacheable: true" in text


def test_example_directory_only_contains_documented_files() -> None:
    """Surface guard: no orphan helper scripts in the example dir."""
    entries = {p.name for p in EXAMPLE_DIR.iterdir() if p.is_file()}
    assert entries == {"blueprint.yaml", "playbook.yaml", "README.md"}, (
        f"unexpected entries in examples/hello/: {entries}"
    )
