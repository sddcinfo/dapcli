#!/usr/bin/env python3
"""Local CI parity runner -- mirror the GitHub Actions checks pre-push.

CI is the fail-safe, not the first line of detection. Every step here
lines up with a step in ``.github/workflows/tests.yml`` so a green
local run predicts a green PR. If you add a CI step, add it here too.

Lanes:
  * lint -- ruff check + ruff format --check
  * ceiling -- house 1000-line file-size ceiling (vendored stdlib checker)
  * tests -- pytest hermetic suite (incl. rules-as-tests hygiene)

Usage:
  python3 scripts/ci_local.py                  # full pipeline
  python3 scripts/ci_local.py --only lint
  python3 scripts/ci_local.py --only ceiling
  python3 scripts/ci_local.py --only tests
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
import time
from pathlib import Path

import click

ROOT = Path(__file__).resolve().parent.parent


class Step:
    __slots__ = ("argv", "lane", "name", "ok_codes")

    def __init__(self, lane: str, name: str, argv: list[str], ok_codes: tuple[int, ...] = (0,)) -> None:
        self.lane = lane
        self.name = name
        self.argv = argv
        self.ok_codes = ok_codes


STEPS: list[Step] = [
    Step("lint", "ruff check", ["ruff", "check", "src/", "tests/"]),
    Step("lint", "ruff format --check", ["ruff", "format", "--check", "src/", "tests/"]),
    # Fast explicit gate for the house 1000-line ceiling. The same check
    # also runs inside pytest (tests/test_file_ceiling.py); this lane
    # surfaces a ceiling breach early and worst-first without a pytest spin-up.
    # Run via this script's interpreter so the checker uses the same Python.
    Step("ceiling", "file ceiling", [sys.executable, "tools/check_file_ceiling.py", "."]),
    # Invoke pytest via the interpreter running this script (the venv python
    # where `dap` is editable-installed), not a bare `pytest` from $PATH which
    # may resolve to a different interpreter without the package - that mismatch
    # made green-CI but red-local (or vice-versa).
    Step("tests", "pytest", [sys.executable, "-m", "pytest", "-q", "tests/"]),
]


def _plugin_package(plugin_dir: Path) -> str | None:
    """Return the importable package name for a plugin, or None if unknown."""
    src = plugin_dir / "src"
    if not src.is_dir():
        return None
    for candidate in src.iterdir():
        if candidate.is_dir() and (candidate / "__init__.py").exists():
            return candidate.name
    return None


def _plugin_steps() -> list[Step]:
    """One step per installed plugin under ``plugins/`` that has a ``tests/`` dir."""
    out: list[Step] = []
    plugins_dir = ROOT / "plugins"
    if not plugins_dir.is_dir():
        return out
    for plugin_dir in sorted(plugins_dir.iterdir()):
        if not (plugin_dir / "tests").is_dir():
            continue
        pkg = _plugin_package(plugin_dir)
        if pkg is not None and importlib.util.find_spec(pkg) is None:
            continue  # plugin not installed; skip its test step
        rel = plugin_dir.relative_to(ROOT)
        out.append(
            Step(
                "tests",
                f"pytest {rel}",
                [sys.executable, "-m", "pytest", "-q", str(plugin_dir / "tests")],
            )
        )
    return out


STEPS.extend(_plugin_steps())


def _which_or_exit(cmd: str) -> str:
    p = shutil.which(cmd)
    if p is None:
        click.echo(f"ERROR: required tool not on PATH: {cmd}", err=True)
        click.echo(
            "Hint: install with `pip install -e .[test]` inside the project venv.",
            err=True,
        )
        sys.exit(2)
    return p


def _run(step: Step) -> tuple[bool, float]:
    tool = _which_or_exit(step.argv[0])
    argv = [tool] + step.argv[1:]
    started = time.monotonic()
    result = subprocess.run(argv, cwd=ROOT, text=True)
    elapsed = time.monotonic() - started
    ok = result.returncode in step.ok_codes
    return ok, elapsed


@click.command(help="Local CI parity runner.")
@click.option(
    "--only",
    type=click.Choice(["lint", "ceiling", "tests"]),
    default=None,
    help="Run only the named lane.",
)
def main(only: str | None) -> None:
    steps = [s for s in STEPS if only is None or s.lane == only]
    failures: list[str] = []
    total_started = time.monotonic()
    for step in steps:
        click.echo(f"\n[{step.lane}] {step.name}")
        ok, elapsed = _run(step)
        if ok:
            click.echo(f"  ok ({elapsed:.1f}s)")
        else:
            click.echo(f"  FAILED ({elapsed:.1f}s)")
            failures.append(f"{step.lane}/{step.name}")
    total = time.monotonic() - total_started

    click.echo(f"\ntotal: {total:.1f}s")
    if failures:
        click.echo("FAIL: " + ", ".join(failures))
        sys.exit(1)
    click.echo("OK")


if __name__ == "__main__":
    main()
