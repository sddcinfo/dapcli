"""Self-tests for the hygiene scanner.

Every detector in :mod:`tests.test_repo_hygiene` must
- match a known-bad sample, and
- not match a known-good sample.

This protects against regex bugs going unnoticed because the
production tree happens to be clean. Bad samples are constructed via
the same chr-assembly pattern the production patterns use so this
file does not itself trigger any rule.

It also tests :func:`_git_tracked_files`: given a tmp-dir git repo
with mixed tracked and untracked files, the function must return only
the tracked subset.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import test_repo_hygiene as h


def _build_bad(chars: list[int]) -> str:
    return "".join(chr(c) for c in chars)


def test_em_dash_pattern_catches_bad_and_ignores_good() -> None:
    bad = "a" + _build_bad([0x2014]) + "b"
    good = "a -- b"
    assert h.EM_DASH_PATTERN.search(bad)
    assert not h.EM_DASH_PATTERN.search(good)


def test_first_person_pattern_catches_bad_and_ignores_good() -> None:
    bad = "this is what we do here"
    good = "this is what the operator does here"
    assert h.FIRST_PERSON_PATTERN.search(bad)
    assert not h.FIRST_PERSON_PATTERN.search(good)


def test_lab_ip_pattern_catches_bad_and_ignores_good() -> None:
    assert h.LAB_IP_PATTERN.search("server at 10.10.1.5 is the gateway")
    assert not h.LAB_IP_PATTERN.search("server at 10.0.0.5 is the gateway")
    assert not h.LAB_IP_PATTERN.search("server at 192.168.1.5 is the gateway")


def test_sddc_pattern_catches_bad_and_ignores_good() -> None:
    bad = chr(0x73) + "ddc" + ".info domain"
    good = "example.com domain"
    assert h.SDDC_PATTERN.search(bad)
    assert not h.SDDC_PATTERN.search(good)


def test_other_projects_pattern_catches_bad_and_ignores_good() -> None:
    bad = "see also meeting" + "-scribe for examples"
    good = "see also the documentation for examples"
    assert h.OTHER_PROJECTS_PATTERN.search(bad)
    assert not h.OTHER_PROJECTS_PATTERN.search(good)


def test_release_narrative_pattern_catches_bad_and_ignores_good() -> None:
    assert h.RELEASE_NARRATIVE_PATTERN.search("see the CHANGELOG for details")
    assert h.RELEASE_NARRATIVE_PATTERN.search("Status: v0.1.0 pre-release")
    assert not h.RELEASE_NARRATIVE_PATTERN.search("the CLI talks to the portal")


def test_dev_history_pattern_catches_bad_and_ignores_good() -> None:
    """The dev-history pattern flags comments that describe how the code
    got to its current state instead of describing the current behaviour.
    """
    assert h.DEV_HISTORY_PATTERN.search("# fix from code review")
    assert h.DEV_HISTORY_PATTERN.search("# replaces the manual chain we had")
    assert h.DEV_HISTORY_PATTERN.search("# used to be a hard-coded list")
    assert h.DEV_HISTORY_PATTERN.search("# post-incident codification")
    assert not h.DEV_HISTORY_PATTERN.search("# returns the plugin record")
    assert not h.DEV_HISTORY_PATTERN.search("# resolves the dependency graph")


def test_emoji_pattern_catches_bad_and_ignores_good() -> None:
    """The emoji pattern flags pictographic Unicode in text files."""
    rocket = chr(0x1F680)
    check = chr(0x2705)
    assert h.EMOJI_PATTERN.search(f"shipped {rocket}")
    assert h.EMOJI_PATTERN.search(f"all good {check}")
    assert not h.EMOJI_PATTERN.search("plain ascii text only")
    assert not h.EMOJI_PATTERN.search("price: $5.99")


def test_ai_assistant_pattern_catches_bad_and_ignores_good() -> None:
    """The AI-assistant pattern flags chatty filler that production code
    and prose should not contain.
    """
    assert h.AI_ASSISTANT_PATTERN.search("# Let's dive into the parser")  # prose-hygiene: allow
    assert h.AI_ASSISTANT_PATTERN.search("Absolutely! The function returns ...")
    assert h.AI_ASSISTANT_PATTERN.search("Feel free to override the default")
    assert h.AI_ASSISTANT_PATTERN.search("I'll now walk through the steps")
    assert not h.AI_ASSISTANT_PATTERN.search("# The function returns the moid")
    assert not h.AI_ASSISTANT_PATTERN.search("Override the default by passing --foo")


def test_argparse_pattern_catches_bad_and_ignores_good() -> None:
    assert h.ARGPARSE_PATTERN.search("import argparse\nimport os")
    assert h.ARGPARSE_PATTERN.search("from argparse import ArgumentParser")
    assert not h.ARGPARSE_PATTERN.search("import click\nimport os")


def test_provider_key_prefix_pattern_catches_bad_and_ignores_good() -> None:
    bad = "TOKEN = " + chr(0x22) + "g" + "hp_" + "ABCDEF1234567890" + chr(0x22)
    good = "TOKEN = os.environ['GH_TOKEN']"
    assert h.PROVIDER_KEY_PREFIX_PATTERN.search(bad)
    assert not h.PROVIDER_KEY_PREFIX_PATTERN.search(good)


def test_pem_private_key_pattern_catches_bad_and_ignores_good() -> None:
    bad = "-----BEGIN OPENSSH PRIVATE KEY-----"  # sddc-precommit: ignore
    good = "BEGIN CERTIFICATE block"
    assert h.PEM_PRIVATE_KEY_PATTERN.search(bad)
    assert not h.PEM_PRIVATE_KEY_PATTERN.search(good)


def test_high_entropy_assign_pattern_catches_bad_and_ignores_good() -> None:
    blob = "A" * 43 + "="
    bad = 'password = "' + blob + '"'
    good = 'password = os.environ["DAP_BMC_PASSWORD"]'
    assert h.HIGH_ENTROPY_ASSIGN_PATTERN.search(bad)
    assert not h.HIGH_ENTROPY_ASSIGN_PATTERN.search(good)


def test_uuid_literal_pattern_catches_bad_and_ignores_good() -> None:
    bad = "12345678-1234-1234-1234-123456789abc"
    good = "00000000-0000-0000-0000-000000000001"
    assert h.UUID_LITERAL_PATTERN.search(bad)
    assert h.UUID_LITERAL_PATTERN.search(good)
    assert h.PLACEHOLDER_UUID_PATTERN.match(good)
    assert not h.PLACEHOLDER_UUID_PATTERN.match(bad)


def test_git_tracked_files_returns_only_tracked(tmp_path: Path) -> None:
    """Files present on disk but un-tracked must not appear."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "test"], cwd=tmp_path, check=True)
    (tmp_path / "tracked.py").write_text("# tracked\n")
    (tmp_path / "untracked.py").write_text("# untracked\n")
    subprocess.run(["git", "add", "tracked.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=tmp_path, check=True)
    result = h._git_tracked_files(tmp_path, ".py")
    names = [p.name for p in result]
    assert "tracked.py" in names
    assert "untracked.py" not in names


def test_rule_files_are_excluded_from_scan_set(tmp_path: Path) -> None:
    """test_repo_hygiene{,_self}.py are skipped even when tracked."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "test"], cwd=tmp_path, check=True)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_repo_hygiene.py").write_text("# hygiene\n")
    (tmp_path / "tests" / "other.py").write_text("# other\n")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=tmp_path, check=True)
    result = h._git_tracked_files(tmp_path, ".py")
    rels = [p.relative_to(tmp_path).as_posix() for p in result]
    assert "tests/test_repo_hygiene.py" not in rels
    assert "tests/other.py" in rels
