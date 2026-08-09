"""Credential store: 0600 perms, atomic write, get/set/clear."""

import stat

from dap.rest.credentials import CredentialStore


def test_set_creates_0600_file(tmp_path):
    store = CredentialStore(tmp_path / "credentials.json")
    store.set("admin", token="plaintext-test-value")
    mode = stat.S_IMODE((tmp_path / "credentials.json").stat().st_mode)
    assert mode == 0o600


def test_get_after_set_roundtrips(tmp_path):
    store = CredentialStore(tmp_path / "credentials.json")
    store.set("admin", token="tok", client_secret="sec")
    secret = store.get("admin")
    assert secret.token == "tok" and secret.client_secret == "sec"


def test_set_merges_fields(tmp_path):
    store = CredentialStore(tmp_path / "credentials.json")
    store.set("admin", client_secret="sec")
    store.set("admin", token="tok")
    secret = store.get("admin")
    assert secret.token == "tok" and secret.client_secret == "sec"


def test_clear_key_then_whole_user(tmp_path):
    store = CredentialStore(tmp_path / "credentials.json")
    store.set("admin", token="tok", client_secret="sec")
    store.clear("admin", key="token")
    assert store.get("admin").token is None
    assert store.get("admin").client_secret == "sec"
    store.clear("admin")
    assert store.get("admin").client_secret is None


def test_get_unknown_user_is_empty(tmp_path):
    store = CredentialStore(tmp_path / "credentials.json")
    secret = store.get("nobody")
    assert secret.token is None and secret.client_secret is None
