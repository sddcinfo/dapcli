# dapcli

> **Disclaimer: unofficial and unsupported.** Provided for testing and
> evaluation only, on an "AS IS" basis, with no warranty and no support. Not
> affiliated with or endorsed by Dell. See [DISCLAIMER.md](DISCLAIMER.md).

A headless CLI for the Dell Automation Platform orchestrator. Drives
the REST API directly so blueprints, deployments, and secrets can be
managed from a script.

## Why

The portal web UI is the only first-class client shipped with the
platform. Dell's own Python SDKs and Terraform providers point the
opposite way: they let the orchestrator drive Ansible playbooks and
Terraform plans, not the other way around. There is no first-party
tool for an operator who wants to upload blueprints in bulk, rotate
secrets, or snapshot inventory from a script. `dap-cli` is that
tool.

## Prerequisites

- Python 3.14 or newer.
- Network reachability to the orchestrator portal
  (`https://dap-portal.<domain>`).
- An admin username and password for the portal (the same credentials
  used to sign in via the web UI), OR a customer-org admin client's
  client_id + secret + org UUID.

## Install

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[test]'
.venv/bin/dap --help
```

## Configure and log in

Two commands. The first writes a `~/.config/dap-cli/config.json`
pointing at your portal (no secrets in the file). The second prompts
for an admin username + password, completes the OIDC handshake
programmatically (no browser launched), and persists the resulting
session cookies to `~/.config/dap-cli/session-<cluster>.json` at
mode 0600.

```bash
# Point dap-cli at a cluster. The realm UUID is auto-discovered.
dap config init --portal https://dap-portal.example.com

# Log in. Asks for username (visible) then password (hidden).
dap auth login
# admin username: admin
# admin password for 'admin': ********
# logged in as admin; session saved -> ~/.config/dap-cli/session-default.json
```

That is the entire setup. From here, `dap blueprint`, `dap secret`,
`dap inventory`, and `dap deployment` all work against the persisted
session.

The portal session is short-lived (1-2 hours typical). When a
command returns "session expired", re-run `dap auth login`.

## Hello-world blueprint

A minimal blueprint that runs a one-task Ansible playbook inside the
orchestrator's mgmtworker pod and captures a fact into the
deployment's runtime properties. The smallest unit that proves the
engine works:

```bash
dap blueprint upload examples/hello --id hello
dap blueprint deploy hello-1 --blueprint hello
dap blueprint logs hello-1
```

The first run cold-provisions an ansible-core venv inside mgmtworker
(8-15 minutes). Subsequent runs reuse the venv (30-90 seconds). The
deployment's `runtime_properties` will carry a `dap_hello_greeting`
fact.

## Manage a Redfish BMC with a stored password

For a non-trivial example that uses the DAP Secret store (so the BMC
password never lands in the deployment record as plaintext):

```bash
# Push the BMC password into the encrypted DAP Secret store. By
# default `dap secret put` prompts for the value with input hidden
# (like `sudo` or `ssh-add`); the plaintext never appears on argv,
# in shell history, or in any environment variable.
dap secret put dap_bmc_password
# (prompts: value for secret 'dap_bmc_password':)

# For scripted runs, pipe via stdin or point at a file:
pass show bmc/admin | dap secret put dap_bmc_password --value-stdin
# or
dap secret put dap_bmc_password --value-file /run/secrets/bmc

# Upload + deploy the vendor-neutral Redfish blueprint.
dap blueprint upload examples/bmc-redfish --id bmc-redfish
dap blueprint deploy node1 --blueprint bmc-redfish \
    --inputs '{"bmc_host":"10.0.0.10","action":"get_systems"}'
dap blueprint logs node1
```

The deployment record contains only `bmc_password_secret_key:
dap_bmc_password` -- never the password value. The blueprint
resolves it via `{ get_secret: ... }` at execution time, server-side.

## Advanced: non-interactive auth (CI / headless)

If you cannot run `dap auth login` interactively (containerised CI,
unattended automation), persist a customer-org admin API client
once and let dap-cli mint Bearer tokens from it. The client_secret
is read via interactive hidden prompt by default; for CI, pipe via
stdin or read from a managed file.

```bash
dap auth import-client-credentials \
    --client-id 00000000-0000-0000-0000-000000000099 \
    --org-id 00000000-0000-0000-0000-000000000001
# (prompts for client_secret with input hidden)

# CI variants:
pass show dap/client-secret | dap auth import-client-credentials \
    --client-id 00000000-0000-0000-0000-000000000099 \
    --client-secret-stdin

dap auth import-client-credentials \
    --client-id 00000000-0000-0000-0000-000000000099 \
    --client-secret-file /run/secrets/dap_client_secret
```

The credentials persist to `~/.config/dap-cli/api-client.json` at
mode 0600. From that point on, the same `dap blueprint ...`,
`dap secret ...`, `dap inventory ...`, `dap deployment ...`
commands work without a portal session.

On rare DAP 2.0.0.1 installs the portal's OIDC callback is broken
upstream (see `docs/chart-bugs.md`). For those clusters,
`dap auth bootstrap-service-account` provisions the admin client
via the iam-mgmt-svc database directly. Most operators never need
this path.

## Layout

```
dap-cli/
+-- src/dap/
| +-- cli.py top-level Click group registration
| +-- secret_input.py shared `read_secret` helper (TTY prompt /
| | stdin / file). Every subcommand that takes
| | a secret routes through here.
| +-- orch_client.py v3.1 REST client (Cookie: session.id auth)
| +-- config/ `dap config ...`, realm auto-discovery
| +-- auth/ `dap auth login` (browser OIDC),
| | `dap auth import-client-credentials`,
| | `dap auth mint-token`, session persistence
| +-- inventory/ `dap inventory ...` (Dell PowerEdge v2 API)
| +-- blueprint/ `dap blueprint ...` (v3.1 API)
| +-- deployment/ `dap deployment ...` (uninstall / delete)
| +-- secrets/ `dap secret ...` (v3.1 secret store)
| +-- bootstrap/ `dap auth bootstrap-service-account`
| | (SQL fallback for clusters where the
| | portal OIDC callback is broken)
| +-- kube/ SSH+incus runner proxy (bootstrap only)
+-- examples/
| +-- hello/ minimal one-task blueprint walkthrough
| +-- bmc-redfish/ vendor-neutral Redfish + DAP Secret
+-- tests/
| +-- test_repo_hygiene.py codified hard rules
| +-- test_repo_hygiene_self.py proves each rule actually fires
| +-- test_secret_input.py the shared secret-input contract
| +-- conftest.py hermetic-test fixtures
| +-- ... unit + CLI tests per subpackage
+-- .github/workflows/
| +-- tests.yml ruff + pytest + hygiene
| +-- codeql.yml weekly static security scan
| +-- refuse-dev-branch.yml safety net (dev branches are local-only)
+-- .githooks/pre-push local CI parity gate
+-- scripts/ci_local.py run the same lanes as the CI workflow
+-- docs/
    +-- chart-bugs.md known upstream issues + workarounds
    +-- operating-the-cli.md long-form operator docs
```

## The codified rules

The repo's hard rules (line limits, banned tokens, hermetic test
discipline, no AI-speak in docstrings) live in
`tests/test_repo_hygiene.py` as machine-checkable assertions. Failing
a rule fails CI. There is no separate human-readable conventions doc.
