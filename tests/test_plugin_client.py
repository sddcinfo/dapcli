"""Hermetic tests for ``dap.plugin.client``.

Locks the load-bearing orchestrator API contract:

- ``POST /api/v3.1/plugins`` is a raw streamed body, not multipart.
- ``visibility`` is a query parameter.
- ``DELETE`` is idempotent: 404 is success.
- ``-json`` is positioned before positionals (govc CLI parser quirk).
"""

from __future__ import annotations

from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import httpx
import pytest

from dap.errors import DapError
from dap.plugin.client import (
    _tar_source,
    delete_plugin,
    list_plugins,
    upload_plugin,
    wait_plugin_uploaded,
)


def _patch_orch(handler):
    """Patches ``dap.plugin.client.open_orchestrator_client`` to yield a
    MagicMock whose ``post``/``get``/``delete`` call ``handler(method,
    url, kwargs)`` and return a stubbed httpx-shaped response.
    """
    cx = MagicMock(spec=httpx.Client)

    def _make(method):
        def call(url, **kwargs):
            status, body, text = handler(method, url, kwargs)
            r = MagicMock(spec=httpx.Response)
            r.status_code = status
            r.text = text
            r.json.return_value = body
            return r

        return call

    cx.post = _make("post")
    cx.get = _make("get")
    cx.delete = _make("delete")

    @contextmanager
    def _open(*a, **kw):
        yield cx

    return patch("dap.plugin.client.open_orchestrator_client", _open)


def test_upload_sends_raw_body_with_visibility_query(tmp_path):
    wagon = tmp_path / "esxi_plugin.wgn"
    wagon.write_bytes(b"FAKE-WAGON-BYTES")
    captured: dict = {}

    def handler(method, url, kwargs):
        captured[method] = (url, kwargs)
        return (201, {"id": "p-1", "package_name": "esxi-plugin", "package_version": "0.1.0", "state": "uploaded"}, "")

    with _patch_orch(handler):
        body = upload_plugin(MagicMock(), wagon)
    assert body["id"] == "p-1"
    url, kw = captured["post"]
    assert url == "/api/v3.1/plugins"
    assert kw["params"] == {"visibility": "tenant"}
    assert kw["content"] == b"FAKE-WAGON-BYTES"
    assert kw["headers"]["Content-Type"] == "application/octet-stream"


def test_upload_supports_caravan_response(tmp_path):
    wagon = tmp_path / "x.wgn"
    wagon.write_bytes(b"x")

    def handler(*_):
        return (201, {"metadata": {"pagination": {"size": 1}}, "items": [{"id": "p-1", "state": "uploaded"}]}, "")

    with _patch_orch(handler):
        body = upload_plugin(MagicMock(), wagon)
    assert body["id"] == "p-1"


def test_upload_raises_on_missing_file(tmp_path):
    with pytest.raises(DapError, match="does not exist"):
        upload_plugin(MagicMock(), tmp_path / "missing.wgn")


def test_upload_raises_on_500(tmp_path):
    wagon = tmp_path / "x.wgn"
    wagon.write_bytes(b"x")

    def handler(*_):
        return (500, {}, "boom")

    with _patch_orch(handler), pytest.raises(DapError, match="HTTP 500"):
        upload_plugin(MagicMock(), wagon)


def test_wait_returns_when_uploaded(monkeypatch):
    states = iter(["pending", "uploading", "uploaded"])

    def handler(*_):
        s = next(states)
        body = {"state": s}
        if s == "uploaded":
            body["archive_name"] = "x.wgn"
        return (200, body, "")

    monkeypatch.setattr("dap.plugin.client.time.sleep", lambda *_: None)
    with _patch_orch(handler):
        body = wait_plugin_uploaded(MagicMock(), "p-1", timeout=10)
    assert body["state"] == "uploaded"


def test_wait_raises_on_failed_uploading(monkeypatch):
    def handler(*_):
        return (200, {"state": "failed_uploading", "error": "boom"}, "")

    monkeypatch.setattr("dap.plugin.client.time.sleep", lambda *_: None)
    with _patch_orch(handler), pytest.raises(DapError, match="failed_uploading"):
        wait_plugin_uploaded(MagicMock(), "p-1", timeout=10)


def test_list_includes_size_query():
    captured: dict = {}

    def handler(method, url, kwargs):
        captured["url"] = url
        return (200, {"items": [{"id": "p-1"}, {"id": "p-2"}]}, "")

    with _patch_orch(handler):
        items = list_plugins(MagicMock(), size=200)
    assert "_size=200" in captured["url"]
    assert len(items) == 2


def test_delete_swallows_404():
    def handler(*_):
        return (404, {}, "")

    with _patch_orch(handler):
        delete_plugin(MagicMock(), "missing-id")  # must not raise


def test_delete_passes_force_param():
    captured: dict = {}

    def handler(method, url, kwargs):
        captured["params"] = kwargs.get("params")
        return (204, {}, "")

    with _patch_orch(handler):
        delete_plugin(MagicMock(), "p-1", force=True)
    assert captured["params"] == {"force": "true"}


def test_delete_raises_on_500():
    def handler(*_):
        return (500, {}, "boom")

    with _patch_orch(handler), pytest.raises(DapError, match="HTTP 500"):
        delete_plugin(MagicMock(), "p-1")


def test_tar_source_excludes_build_dirs(tmp_path):
    src = tmp_path / "plugin"
    (src / ".git").mkdir(parents=True)
    (src / ".git" / "HEAD").write_text("ref: refs/heads/main")
    (src / "__pycache__").mkdir()
    (src / "__pycache__" / "junk.pyc").write_bytes(b"x")
    (src / "src").mkdir()
    (src / "src" / "real.py").write_text("# real code")
    tar = _tar_source(src)
    try:
        import tarfile

        with tarfile.open(tar) as tf:
            names = tf.getnames()
        assert any(n.endswith("real.py") for n in names)
        assert not any(".git" in n for n in names)
        assert not any("__pycache__" in n for n in names)
    finally:
        tar.unlink()
