"""Root conftest for the plugins/ tree.

Populates ``collect_ignore`` to skip test directories for plugins that
are not installed, so a manual ``pytest plugins/<name>/tests`` exits 5
(no tests collected) rather than crashing at test-file import time.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

_PLUGINS_DIR = Path(__file__).parent


def _plugin_package(plugin_dir: Path) -> str | None:
    src = plugin_dir / "src"
    if not src.is_dir():
        return None
    for candidate in src.iterdir():
        if candidate.is_dir() and (candidate / "__init__.py").exists():
            return candidate.name
    return None


collect_ignore: list[str] = []
for _plugin_dir in _PLUGINS_DIR.iterdir():
    if not _plugin_dir.is_dir():
        continue
    _pkg = _plugin_package(_plugin_dir)
    if _pkg is not None and importlib.util.find_spec(_pkg) is None:
        collect_ignore.append(str(_plugin_dir / "tests"))
