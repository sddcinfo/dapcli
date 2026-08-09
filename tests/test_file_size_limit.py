"""Hard cap: no first-party source file may exceed 1000 lines.

Large command modules are split into packages instead. Splitting a
growing module early is cheaper than untangling a 2000-line "utils.py"
later, and keeping every module readable in one screen is a force-
multiplier when onboarding new contributors.
"""

from __future__ import annotations

from pathlib import Path

MAX_LINES = 1000
_SRC = Path(__file__).resolve().parent.parent / "src"


def test_no_source_file_exceeds_1000_lines() -> None:
    offenders: list[str] = []
    for path in sorted(_SRC.rglob("*.py")):
        rel = str(path.relative_to(_SRC.parent))
        with path.open("rb") as fh:
            n = sum(1 for _ in fh)
        if n > MAX_LINES:
            offenders.append(f"{rel}: {n} lines")
    assert not offenders, (
        f"file(s) exceed the {MAX_LINES}-line hard limit. Split into a package/modules:\n  " + "\n  ".join(offenders)
    )
