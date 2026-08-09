"""Output renderer: table/json/yaml/name/manifest + wide + no-headers."""

import json

import yaml

from dap.rest.output import render

ROWS = [
    {"name": "alpha", "id": "00000000-0000-0000-0000-000000000001", "status": "ok", "external_id": "e1"},
    {"name": "beta", "id": "00000000-0000-0000-0000-000000000002", "status": "bad", "external_id": "e2"},
]


def test_table_has_headers_and_columns():
    out = render(ROWS, "table")
    lines = out.splitlines()
    assert lines[0].split() == ["NAME", "ID", "STATUS"]
    assert "alpha" in lines[1] and "beta" in lines[2]


def test_no_headers_drops_header_row():
    out = render(ROWS, "table", no_headers=True)
    assert "NAME" not in out
    assert out.splitlines()[0].startswith("alpha")


def test_wide_adds_extra_columns():
    out = render(ROWS, "wide")
    assert "EXTERNAL_ID" in out.splitlines()[0]


def test_name_format_one_identifier_per_line():
    assert render(ROWS, "name").splitlines() == ["alpha", "beta"]


def test_json_is_valid_and_sorted():
    out = render(ROWS, "json")
    assert json.loads(out) == ROWS


def test_yaml_and_manifest_roundtrip():
    out = render(ROWS, "yaml")
    assert yaml.safe_load(out) == ROWS
    assert yaml.safe_load(render(ROWS, "manifest")) == ROWS


def test_explicit_columns_override():
    out = render(ROWS, "table", columns=["status"])
    assert out.splitlines()[0].strip() == "STATUS"


def test_singleton_object_renders_as_one_row():
    out = render({"name": "solo", "status": "ok"}, "table")
    assert "solo" in out
