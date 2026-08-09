"""Generate the resource catalog modules from the API registry.

Reads ``docs/api-registry/registry.json`` (the registry of every resource type
and its endpoint path) and writes ``src/dap/rest/resources/portal.py`` and
``orchestrator.py``. Re-run after updating the registry to regenerate; do not
hand-edit the generated modules.
"""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "docs" / "api-registry" / "registry.json"
OUT = ROOT / "src" / "dap" / "rest" / "resources"

# registry component label -> (output module, Resource.component value)
COMPONENTS = {
    "portal": ("portal.py", "portal"),
    "orchestrator-neo": ("orchestrator.py", "orchestrator"),
}

HEADER = '''"""Generated resource catalog -- do not edit by hand.

Produced by ``scripts/gen_catalog.py`` from the API registry
(``docs/api-registry/registry.json``).
"""
from dap.rest.registry import Resource

RESOURCES = [
'''


def real_list_key(value):
    # the extractor records "(object)"/"(bare-list)" for non-enveloped bodies
    if value in (None, "(object)", "(bare-list)"):
        return None
    return value


def render(entry, component_value):
    parts = [
        f'name="{entry["name"]}"',
        f'kind="{entry["kind"]}"',
        f'component="{component_value}"',
        f"verbs={tuple(entry['verbs'])!r}",
    ]
    if entry.get("wire_path"):
        parts.append(f'get_path="{entry["wire_path"]}"')
    if entry.get("shortnames"):
        parts.append(f"shortnames={tuple(entry['shortnames'])!r}")
    key = real_list_key(entry.get("list_key"))
    if key:
        parts.append(f'list_key="{key}"')
    if entry.get("wire_query"):
        parts.append(f'default_query="{entry["wire_query"]}"')
    return "    Resource(" + ", ".join(parts) + "),"


def main():
    data = json.loads(REGISTRY.read_text())
    for label, (module, component_value) in COMPONENTS.items():
        rows = sorted(
            (e for e in data if e["component"] == label),
            key=lambda e: e["name"],
        )
        lines = [HEADER]
        lines.extend(render(e, component_value) for e in rows)
        lines.append("]\n")
        (OUT / module).write_text("\n".join(lines))
        print(f"wrote {OUT / module} ({len(rows)} resources)")
    # normalize formatting so the generated modules pass `ruff format --check`
    subprocess.run([sys.executable, "-m", "ruff", "format", str(OUT)], check=True)


if __name__ == "__main__":
    raise SystemExit(main())
