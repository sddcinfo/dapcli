"""Output rendering for the generic command layer.

Supports the formats the reference CLI exposes:

- ``table`` (default) / ``wide`` -- aligned columns; ``wide`` adds more.
- ``json`` / ``yaml`` -- the raw payload.
- ``name`` -- one identifier per line (scripting).
- ``manifest`` -- a round-trippable YAML document for ``apply``/``diff``/``edit``.
"""

from __future__ import annotations

import json
from typing import Any

import yaml

# column auto-selection: first matches present in the data, in priority order
_DEFAULT_COLS = ["name", "id", "kind", "status", "state", "type"]
_WIDE_EXTRA = ["external_id", "orchestrator_name", "blueprint_name", "created", "last_modified"]


def _as_rows(data: Any) -> list[dict]:
    if isinstance(data, list):
        return [d for d in data if isinstance(d, dict)]
    if isinstance(data, dict):
        return [data]
    return []


def _identifier(row: dict) -> str:
    for key in ("name", "id", "external_id"):
        if row.get(key):
            return str(row[key])
    return "<unknown>"


def _columns(rows: list[dict], wide: bool, override: list[str] | None) -> list[str]:
    if override:
        return override
    present = set().union(*(r.keys() for r in rows)) if rows else set()
    cols = [c for c in _DEFAULT_COLS if c in present]
    if wide:
        cols += [c for c in _WIDE_EXTRA if c in present]
    return cols or ["name"]


def _table(rows: list[dict], *, wide: bool, no_headers: bool, columns: list[str] | None) -> str:
    if not rows:
        return ""
    cols = _columns(rows, wide, columns)
    headers = [c.upper() for c in cols]
    cells = [[str(r.get(c, "")) for c in cols] for r in rows]
    widths = [max(len(headers[i]), *(len(row[i]) for row in cells)) for i in range(len(cols))]
    lines = []
    if not no_headers:
        lines.append("  ".join(h.ljust(widths[i]) for i, h in enumerate(headers)))
    for row in cells:
        lines.append("  ".join(row[i].ljust(widths[i]) for i in range(len(cols))))
    return "\n".join(lines)


def render(
    data: Any,
    fmt: str = "table",
    *,
    no_headers: bool = False,
    columns: list[str] | None = None,
) -> str:
    if fmt == "json":
        return json.dumps(data, indent=2, sort_keys=True)
    if fmt in ("yaml", "manifest"):
        return yaml.safe_dump(data, default_flow_style=False, sort_keys=True).rstrip("\n")
    rows = _as_rows(data)
    if fmt == "name":
        return "\n".join(_identifier(r) for r in rows)
    if fmt in ("table", "wide"):
        return _table(rows, wide=(fmt == "wide"), no_headers=no_headers, columns=columns)
    raise ValueError(f"unknown output format: {fmt}")
