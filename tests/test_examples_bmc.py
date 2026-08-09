"""Regression guards for `examples/bmc-redfish/`. Hermetic; no network."""

from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_DIR = REPO_ROOT / "examples" / "bmc-redfish"


def test_blueprint_is_ascii_only() -> None:
    data = (EXAMPLE_DIR / "blueprint.yaml").read_bytes()
    bad = [(i, b) for i, b in enumerate(data) if b > 0x7F]
    assert not bad, f"blueprint contains non-ASCII bytes at offsets {bad[:5]}"


def test_playbook_is_ascii_only() -> None:
    data = (EXAMPLE_DIR / "playbook.yaml").read_bytes()
    bad = [(i, b) for i, b in enumerate(data) if b > 0x7F]
    assert not bad, f"playbook contains non-ASCII bytes at offsets {bad[:5]}"


def test_blueprint_resolves_bmc_password_via_get_secret() -> None:
    """The plaintext password MUST never appear as a deployment input.

    Passing it via `{ get_input: bmc_password }` would persist
    plaintext in postgres. The only correct shape resolves it from
    the DAP Secret store via `{ get_secret: ... }` at execution
    time.
    """
    text = (EXAMPLE_DIR / "blueprint.yaml").read_text()
    assert "bmc_password: { get_secret:" in text, (
        "bmc_password MUST be resolved via { get_secret: ... }; "
        "passing it as a deployment input would persist plaintext"
    )
    assert "{ get_input: bmc_password }" not in text, "blueprint MUST NOT reference bmc_password as a direct input"
    assert "bmc_password_secret_key:" in text, (
        "blueprint must declare a `bmc_password_secret_key` input - "
        "the secret KEY name is what gets stored in the deployment "
        "record, not the value"
    )


def test_blueprint_declares_dell_nodes_root_inline() -> None:
    text = (EXAMPLE_DIR / "blueprint.yaml").read_text()
    assert "dell.nodes.Root: {}" in text


def test_blueprint_wires_lifecycle_to_dell_tasks() -> None:
    text = (EXAMPLE_DIR / "blueprint.yaml").read_text()
    assert "cloudify.interfaces.lifecycle" in text
    assert "ansible.plugins_ansible.tasks.precreate" in text
    assert "ansible.plugins_ansible.tasks.run" in text
    assert "ansible.plugins_ansible.tasks.store_facts" in text
    assert "ansible.plugins_ansible.tasks.cleanup" in text


def test_blueprint_enables_store_facts_as_node_property() -> None:
    """The store_facts task reads `{get_property: [SELF, store_facts]}`;
    the flag MUST live as a node property to take effect. Without it
    the captured Redfish facts stay inside the playbook venv and never
    surface in the deployment's runtime_properties.
    """
    doc = yaml.safe_load((EXAMPLE_DIR / "blueprint.yaml").read_text())
    node = doc["node_templates"]["bmc"]
    assert node["properties"].get("store_facts") is True, (
        "node template MUST carry `store_facts: true` in its "
        "`properties` block, or the captured Redfish facts never "
        "reach runtime_properties on the REST surface"
    )


def test_blueprint_imports_ansible_plugin_and_dsl_1_5() -> None:
    doc = yaml.safe_load((EXAMPLE_DIR / "blueprint.yaml").read_text())
    assert doc["tosca_definitions_version"] == "cloudify_dsl_1_5"
    assert "plugin:ansible-plugin" in doc.get("imports", [])


def test_inputs_example_omits_plaintext_password() -> None:
    """The shipped inputs example MUST NOT contain a `bmc_password`
    key. The pattern is: store the value in a DAP Secret, pass only
    the key name as input.
    """
    doc = yaml.safe_load((EXAMPLE_DIR / "inputs.example.yaml").read_text())
    assert "bmc_password" not in doc, (
        "inputs.example.yaml must NOT carry a bmc_password key; the value lives in the DAP Secret store"
    )
    assert "bmc_password_secret_key" in doc


def test_playbook_captures_redfish_facts_as_cacheable() -> None:
    text = (EXAMPLE_DIR / "playbook.yaml").read_text()
    assert "set_fact:" in text
    assert "dap_redfish_systems:" in text
    assert "cacheable: true" in text
