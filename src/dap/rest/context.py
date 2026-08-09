"""Per-invocation context shared across the generic command layer.

A single :class:`Invocation` is built once from the root group's global flags
and stashed on Click's ``ctx.obj``. Every generic verb pulls the resolved
config, output preferences, and a ready-to-use :class:`RestClient` from it, so
auth resolution and flag plumbing live in exactly one place.
"""

from __future__ import annotations

from dataclasses import dataclass

from .auth import TokenProvider
from .client import ClientOptions, RestClient
from .config import Config, load_config, resolve_binding
from .credentials import CredentialStore

# orchestrator outcome subcommands all resolve to the orchestrator binding
_OUTCOME_TO_COMPONENT = {"neo": "orchestrator", "dpc": "orchestrator", "ai": "orchestrator"}


@dataclass
class Invocation:
    config: Config
    store: CredentialStore
    output: str = "table"
    no_headers: bool = False
    curl: bool = False
    dry_run: str = "none"
    include_token: bool = False
    namespace: str | None = None
    context_name: str | None = None
    insecure: bool = False
    server_override: str | None = None
    token_override: str | None = None

    @classmethod
    def build(cls, **kw) -> Invocation:
        return cls(config=load_config(), store=CredentialStore(), **kw)

    def registry_component(self, component: str) -> str:
        """Map a CLI component ('portal'|'neo'|'dpc'|'ai') to a registry key."""
        return "portal" if component == "portal" else "orchestrator"

    def client_for(self, component: str) -> RestClient:
        """Build an authenticated client for a CLI component."""
        options = ClientOptions(curl=self.curl, dry_run=self.dry_run, include_token=self.include_token)
        # explicit --server + --token bypass the contexts store entirely
        if self.server_override and self.token_override:
            return RestClient(self.server_override, self.token_override, insecure=self.insecure, options=options)
        binding_component = "portal" if component == "portal" else "orchestrator"
        binding = resolve_binding(self.config, binding_component, context_name=self.context_name)
        server = self.server_override or binding.cluster.server
        token = self.token_override or TokenProvider(self.config, self.store).bearer(binding)
        insecure = self.insecure or binding.cluster.insecure_skip_tls_verify
        return RestClient(server, token, insecure=insecure, ca_bundle=binding.cluster.ca_bundle, options=options)
