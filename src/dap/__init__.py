"""dapcli: a headless CLI for the Dell Automation Platform.

Public entry point is :func:`dap.cli.cli`, registered as the ``dap``
console script in ``pyproject.toml``. Sub-packages expose:

- :mod:`dap.config`     -- cluster configuration loading + CLI
- :mod:`dap.auth`       -- OIDC token mint + login fallback + CLI
- :mod:`dap.inventory`  -- Redfish endpoint management + CLI
- :mod:`dap.bootstrap`  -- one-shot admin client provisioning + CLI
- :mod:`dap.kube`       -- SSH+incus runner proxy used by bootstrap

Hard rules for the codebase live in ``tests/test_repo_hygiene.py``
as machine-checkable assertions. A failing rule fails CI. The
README does not restate them.
"""

from __future__ import annotations

__version__ = "0.1.0"
