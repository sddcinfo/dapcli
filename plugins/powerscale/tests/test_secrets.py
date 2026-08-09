"""Tests for the DAP Secret store wrapper.

Verifies idempotent create-or-update and swallow-not-found delete. The
``cloudify.manager.get_rest_client`` shim in ``conftest.py`` returns a
fresh ``MagicMock`` per test, so each test owns the secrets client
surface and can assert exactly how the plugin calls it.
"""

from __future__ import annotations

import pytest

pytest.importorskip("powerscale_plugin", reason="powerscale_plugin not installed")

import pytest

from powerscale_plugin.secrets import SecretStore, SecretStoreError


def test_create_or_update_uses_update_if_exists(rest_client):
    SecretStore().create_or_update("k", "v")
    rest_client.secrets.create.assert_called_once_with(
        key="k", value="v", visibility="tenant", update_if_exists=True
    )


def test_create_or_update_falls_back_on_older_signatures(rest_client):
    # First call (with update_if_exists=) raises TypeError; the fallback
    # path should call .create without that kwarg.
    def maybe(*args, **kwargs):
        if "update_if_exists" in kwargs:
            raise TypeError("unexpected kwarg")
        return None

    rest_client.secrets.create.side_effect = maybe
    SecretStore().create_or_update("k", "v")
    # Last call should be a plain .create without update_if_exists
    args, kwargs = rest_client.secrets.create.call_args
    assert "update_if_exists" not in kwargs
    assert kwargs.get("value") == "v"


def test_create_or_update_recovers_from_conflict(rest_client):
    state = {"calls": 0}

    def maybe(*args, **kwargs):
        state["calls"] += 1
        if state["calls"] == 1 and "update_if_exists" in kwargs:
            raise TypeError("older client")
        if state["calls"] == 2:
            raise Exception("Secret already exists (HTTP 409)")
        return None

    rest_client.secrets.create.side_effect = maybe
    SecretStore().create_or_update("k", "v")
    rest_client.secrets.update.assert_called_once_with(key="k", value="v")


def test_create_or_update_propagates_unknown_failure(rest_client):
    def boom(*args, **kwargs):
        if "update_if_exists" in kwargs:
            raise TypeError("older client")
        raise Exception("permission denied")

    rest_client.secrets.create.side_effect = boom
    with pytest.raises(SecretStoreError):
        SecretStore().create_or_update("k", "v")


def test_delete_swallows_not_found(rest_client):
    rest_client.secrets.delete.side_effect = Exception("not found (HTTP 404)")
    # Should NOT raise
    SecretStore().delete("k")
    rest_client.secrets.delete.assert_called_once_with(key="k")


def test_delete_propagates_other_errors(rest_client):
    rest_client.secrets.delete.side_effect = Exception("permission denied (500)")
    with pytest.raises(SecretStoreError):
        SecretStore().delete("k")


def test_update_propagates_failure(rest_client):
    rest_client.secrets.update.side_effect = Exception("502")
    with pytest.raises(SecretStoreError):
        SecretStore().update("k", "v")
