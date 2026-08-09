"""Top-level workflows for the ESXi plugin.

Workflows operate at the deployment level (``dap blueprint execute <dep>
<workflow>``) and can resolve any node-instance relationship to drive
multi-node actions.
"""

from __future__ import annotations

from cloudify.decorators import workflow
from cloudify.exceptions import NonRecoverableError


@workflow
def revert_snapshot(ctx, snapshot_node_instance_id: str, **kwargs):
    """Revert a VM to a named snapshot. Reserved for v0.2."""
    raise NonRecoverableError("revert_snapshot is declared but not yet implemented")
