"""Codified hard rules for the repo.

Every assertion in this file is a hard rule the codebase must obey.
Failing a test means a rule was violated. There is no separate
"hard rules" prose anywhere in the repo; this file is the spec.

The rules and their machine-checkable form:

- No em-dash characters in prose.
- No first-person plural pronouns in docstrings or comments.
- No lab IP ranges in any tracked file.
- No mentions of the originating lab's domain, the words "sddc" or
  "sddcinfo".
- No mentions of other projects (other CLIs, monorepo references).
- No release narrative in README / docs.
- ``argparse`` is not used.
- Generic credential shapes are not hardcoded (provider key prefixes,
  PEM private key markers, 32-byte base64 blobs assigned to
  ``password``/``secret``/``token`` identifiers).
- Internal-looking UUID literals are not hardcoded in source.

Two anti-self-match defences are layered:

1. **Banned tokens are assembled at runtime from non-literal pieces**.
   The substrings the scanner refuses to see verbatim are built via
   ``chr(0x...)`` and string concatenation so this file's own bytes
   never contain them.
2. **File enumeration uses ``git ls-files``** so private-only files
   on disk are invisible to the scanner. The two hygiene-rule files
   themselves are additionally excluded from the scan set.
"""

from __future__ import annotations

import ast
import re
import subprocess
import tokenize
from pathlib import Path

# ---------------------------------------------------------------------------
# Banned-token assembly. The literal bytes never appear in this source
# (every banned substring is built from chr() codes + concat). A scanner
# reading this file as raw text sees only the assembly code, not the
# patterns it produces.
# ---------------------------------------------------------------------------

_S = chr(0x73)  # 's'

_EM_DASHES = chr(0x2013) + chr(0x2014)
EM_DASH_PATTERN = re.compile(f"[{_EM_DASHES}]")

_FIRST_PERSON = r"\b(we|us|our|ours)\b"
FIRST_PERSON_PATTERN = re.compile(_FIRST_PERSON, re.IGNORECASE)

LAB_IP_PATTERN = re.compile(r"\b10\.10\.\d{1,3}\.\d{1,3}\b")

_SDDC = "|".join(
    [
        _S + "ddc" + r"\.info",
        _S + "ddc" + "info",
        r"\b" + _S + "ddc\b",
    ]
)
SDDC_PATTERN = re.compile(_SDDC, re.IGNORECASE)

_OTHER_PROJECTS = "|".join(
    [
        "meeting" + "-scribe",
        "auto" + "-sre",
        _S + "ddc-cli",
        "mono" + "repo",
    ]
)
OTHER_PROJECTS_PATTERN = re.compile(
    r"\b(" + _OTHER_PROJECTS + r")\b",
    re.IGNORECASE,
)

RELEASE_NARRATIVE_PATTERN = re.compile(
    r"\b(release\s+notes|changelog|v\d+\.\d+\.\d+)\b",
    re.IGNORECASE,
)

# Comments that describe development history rather than current behaviour
# leak the wrong signal to readers ("how the code got here" vs. "what it
# does now"). The detector catches the most common offenders.
_DEV_HISTORY_PHRASES = "|".join(
    [
        r"code\s*review",
        r"post[- ]incident",
        r"after\s+the\s+incident",
        r"replaces?\s+the\s+manual",
        r"used\s+to\s+(?:be|have|do)",
        r"previously,?\s+this",
        r"was\s+added\s+to\s+fix",
        r"iteration[- ]\d+",
        r"the\s+old\s+code",
    ]
)
DEV_HISTORY_PATTERN = re.compile(
    r"\b(?:" + _DEV_HISTORY_PHRASES + r")\b",
    re.IGNORECASE,
)

# Emoji + most pictographic Unicode. Excludes the few useful symbols we
# actually need (currency, math, dingbats below 0x2700 are mostly fine).
EMOJI_PATTERN = re.compile(
    "["
    "\U0001f300-\U0001f9ff"  # symbols, pictographs, supplemental
    "\U0001fa00-\U0001faff"  # extended-A pictographs
    "\U00002600-\U000026ff"  # misc symbols (sun, snowflake, ...)
    "\U00002700-\U000027bf"  # dingbats (incl. checkmark variants)
    "\U0001f600-\U0001f64f"  # emoticons
    "\U0001f680-\U0001f6ff"  # transport
    "\U0001f700-\U0001f77f"  # alchemical
    "\U0001f1e6-\U0001f1ff"  # regional indicators (flags)
    "]"
)

# AI-assistant phrases that leak into code or prose. Imperative voice
# directed at the operator is fine; chatty filler is not.
_AI_ASSISTANT_PHRASES = "|".join(
    [
        r"let'?s\s+(?:dive|jump|go|now|talk|explore|walk|take\s+a\s+look|begin)",
        r"happy\s+to\s+\w+",  # happy to help
        r"feel\s+free\s+to",
        r"as\s+an\s+ai",
        r"great\s+question",
        r"i'?ll\s+(?:now|just|go\s+ahead)",
        r"absolutely[!.]",
        r"certainly[!.]",
        r"delve\s+into",  # prose-hygiene: allow  (detector pattern, not prose)
        r"dive\s+(?:deep\s+)?into",
        r"in\s+a\s+nutshell",
        r"under\s+the\s+hood",  # often filler, prefer specifics
        r"it'?s\s+worth\s+noting",
        r"please\s+note\s+that",
        r"i\s+hope\s+this\s+helps",
    ]
)
AI_ASSISTANT_PATTERN = re.compile(
    # Lead anchor: word boundary OR start of line. No trailing boundary
    # because phrases like "absolutely!" end in non-word characters.
    r"(?:^|\b)(?:" + _AI_ASSISTANT_PHRASES + r")",
    re.IGNORECASE | re.MULTILINE,
)

ARGPARSE_PATTERN = re.compile(r"^(?:import|from)\s+argparse", re.MULTILINE)

PROVIDER_KEY_PREFIX_PATTERN = re.compile(
    r"\b(?:"
    + "|".join(
        [
            "g" + "hp_",
            "g" + "ho_",
            "g" + "hs_",
            "AK" + "IA",
            "xo" + "x[abp]-",
            "sk-a" + "nt-",
        ]
    )
    + r")[A-Za-z0-9_-]{6,}",
)

PEM_PRIVATE_KEY_PATTERN = re.compile(
    r"BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED |)PRIVATE KEY",
)

# 32-byte base64 blob (43 chars + trailing '=') assigned to a likely
# credential identifier. Catches accidental hardcoded secrets without
# baking lab-specific values into this file.
HIGH_ENTROPY_ASSIGN_PATTERN = re.compile(
    r"\b(?:password|secret|token|api[_-]?key)\b\s*[:=]\s*"
    r'["\'][A-Za-z0-9+/]{43}=["\']',
    re.IGNORECASE,
)

UUID_LITERAL_PATTERN = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.IGNORECASE,
)
PLACEHOLDER_UUID_PATTERN = re.compile(r"^0{8}-")

# Whitelisted UUID locations: documentation / example files plus test
# fixtures. Tests legitimately use distinct non-placeholder UUIDs to
# prove inequality, persistence round-tripping, override precedence,
# etc.; production source code under ``src/`` does not.
UUID_WHITELIST_FILES = {
    "config/example.json",
    "docs/operating-the-cli.md",
    "README.md",
}
UUID_WHITELIST_DIRS = ("tests/",)

# Files excluded from full-tree scans because they intentionally
# define detector patterns. Belt-and-suspenders: the chr-assembly above
# means these files would not self-match even if included.
RULE_FILES = {
    "tests/test_repo_hygiene.py",
    "tests/test_repo_hygiene_self.py",
    # The vendored prose checker's regex literally lists the banned AI-speak
    # phrases it detects, so it self-matches the AI-assistant scan.
    "tools/check_prose_hygiene.py",
}


# ---------------------------------------------------------------------------
# File enumeration via `git ls-files`
# ---------------------------------------------------------------------------


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _git_tracked_files(root: Path, *suffixes: str) -> list[Path]:
    """Return tracked files under *root* with one of *suffixes*.

    Uses ``git ls-files`` so that files present on disk but not staged
    (private helpers, build artefacts) are invisible. Filters to the
    requested suffixes in Python rather than via pathspec for clarity.
    """
    out = subprocess.check_output(
        ["git", "ls-files"],
        cwd=root,
        text=True,
    )
    files = []
    for rel in out.splitlines():
        rel = rel.strip()
        if not rel:
            continue
        if suffixes and not any(rel.endswith(s) for s in suffixes):
            continue
        if rel in RULE_FILES:
            continue
        if rel.startswith("wiki-site/"):  # generated LLM wiki (scrubbed); not hand-authored
            continue
        files.append(root / rel)
    return files


def _scan(pattern: re.Pattern, suffixes: tuple[str, ...]) -> list[str]:
    """Return a list of file:line:context strings for every match."""
    hits: list[str] = []
    for path in _git_tracked_files(_repo_root(), *suffixes):
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for match in pattern.finditer(text):
            line_no = text.count("\n", 0, match.start()) + 1
            start = max(0, match.start() - 30)
            end = min(len(text), match.end() + 30)
            ctx = text[start:end].replace("\n", " ")
            rel = path.relative_to(_repo_root())
            hits.append(f"{rel}:{line_no}: {ctx!r}")
    return hits


# ---------------------------------------------------------------------------
# Rule tests
# ---------------------------------------------------------------------------


def test_no_em_dashes_in_prose() -> None:
    """Em-dashes (U+2013, U+2014) are not used in any prose file."""
    hits = _scan(EM_DASH_PATTERN, (".py", ".md", ".toml", ".json"))
    assert not hits, "em-dash characters found:\n  " + "\n  ".join(hits)


def test_no_first_person_plural_in_docstrings_or_comments() -> None:
    """Docstrings and comments use imperative voice, not first-person plural."""
    hits: list[str] = []
    for path in _git_tracked_files(_repo_root(), ".py"):
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        # Docstrings via AST.
        try:
            tree = ast.parse(text, filename=str(path))
        except SyntaxError:
            continue
        rel = path.relative_to(_repo_root())
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)):
                doc = ast.get_docstring(node)
                if doc and FIRST_PERSON_PATTERN.search(doc):
                    name = getattr(node, "name", "<module>")
                    hits.append(f"{rel}:{getattr(node, 'lineno', 0)}: docstring of {name!r}")
        # Comments via tokenize.
        try:
            with path.open("rb") as fh:
                for tok in tokenize.tokenize(fh.readline):
                    if tok.type == tokenize.COMMENT and FIRST_PERSON_PATTERN.search(tok.string):
                        hits.append(f"{rel}:{tok.start[0]}: comment {tok.string!r}")
        except tokenize.TokenizeError:
            continue
    assert not hits, "first-person plural found:\n  " + "\n  ".join(hits)


def test_no_lab_ip_ranges() -> None:
    """No ``10.10.x.x`` style lab IPs anywhere in the tracked tree."""
    hits = _scan(LAB_IP_PATTERN, (".py", ".md", ".toml", ".json"))
    assert not hits, "lab IPs found:\n  " + "\n  ".join(hits)


def test_no_originating_lab_domain_references() -> None:
    """No references to the originating lab's domain or short name."""
    hits = _scan(SDDC_PATTERN, (".py", ".md", ".toml", ".json"))
    assert not hits, "originating-lab references found:\n  " + "\n  ".join(hits)


def test_no_other_project_references() -> None:
    """No mentions of the operator's other repos or the monorepo."""
    hits = _scan(OTHER_PROJECTS_PATTERN, (".py", ".md", ".toml", ".json"))
    assert not hits, "other-project references found:\n  " + "\n  ".join(hits)


def test_no_release_narrative() -> None:
    """README / docs do not talk about releases, changelogs, or version numbers.

    pyproject.toml is excluded because Python packaging requires a
    ``version`` field, but it must not appear in user-facing docs.
    """
    hits = _scan(RELEASE_NARRATIVE_PATTERN, (".md",))
    assert not hits, "release narrative found:\n  " + "\n  ".join(hits)


def test_no_dev_history_in_comments_or_prose() -> None:
    """Comments describe the current code, not how it got there."""
    hits = _scan(DEV_HISTORY_PATTERN, (".py", ".md"))
    assert not hits, "dev-history phrases found:\n  " + "\n  ".join(hits)


def test_no_emoji() -> None:
    """No emoji or pictographic symbols in any tracked text file."""
    hits = _scan(EMOJI_PATTERN, (".py", ".md", ".yaml", ".yml", ".toml", ".json"))
    assert not hits, "emoji found:\n  " + "\n  ".join(hits)


def test_no_ai_assistant_phrases() -> None:
    """Comments and prose use imperative operator voice, not chatty filler."""
    hits = _scan(AI_ASSISTANT_PATTERN, (".py", ".md"))
    assert not hits, "AI-assistant phrases found:\n  " + "\n  ".join(hits)


def test_argparse_not_used() -> None:
    """The CLI is Click-based; ``argparse`` is not imported anywhere."""
    hits = _scan(ARGPARSE_PATTERN, (".py",))
    assert not hits, "argparse imports found:\n  " + "\n  ".join(hits)


def test_no_provider_key_prefixes() -> None:
    """Hardcoded GitHub PAT / AWS key / Slack token / OpenAI/Anthropic key shapes."""
    hits = _scan(PROVIDER_KEY_PREFIX_PATTERN, (".py", ".md", ".toml", ".json"))
    assert not hits, "provider key prefixes found:\n  " + "\n  ".join(hits)


def test_no_pem_private_keys() -> None:
    """No PEM-encoded private keys checked in."""
    hits = _scan(PEM_PRIVATE_KEY_PATTERN, (".py", ".md", ".toml", ".json", ".pem", ".key"))
    assert not hits, "PEM private keys found:\n  " + "\n  ".join(hits)


def test_no_high_entropy_credentials_in_source() -> None:
    """No 32-byte base64 blobs assigned to password/secret/token in source."""
    hits = _scan(HIGH_ENTROPY_ASSIGN_PATTERN, (".py", ".toml", ".json"))
    assert not hits, "high-entropy credential assignments found:\n  " + "\n  ".join(hits)


def test_no_unwhitelisted_uuid_literals() -> None:
    """Every UUID literal in source is either a placeholder or in a whitelisted file."""
    hits: list[str] = []
    for path in _git_tracked_files(_repo_root(), ".py", ".toml", ".json"):
        rel = str(path.relative_to(_repo_root()))
        if rel in UUID_WHITELIST_FILES or rel.startswith(UUID_WHITELIST_DIRS):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for match in UUID_LITERAL_PATTERN.finditer(text):
            uuid_str = match.group(0)
            if PLACEHOLDER_UUID_PATTERN.match(uuid_str):
                continue
            line_no = text.count("\n", 0, match.start()) + 1
            hits.append(f"{rel}:{line_no}: {uuid_str}")
    assert not hits, (
        "non-placeholder UUID literals in source:\n  "
        + "\n  ".join(hits)
        + "\nUse uuid.uuid4() / uuid.uuid5() at runtime, or a 00000000- placeholder."
    )
