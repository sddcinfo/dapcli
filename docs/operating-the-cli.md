# Operating the CLI

Long-form companion to the README. This document is for the operator
who is using `dap-cli` against a live cluster, not for someone reading
the codebase.

## Initial setup

`dap config init` writes `~/.config/dap-cli/config.json`. The file
contains no secrets, so it can be committed to a dotfiles repo if
useful. Only the portal URL is required; the realm UUID and
orchestrator URL are auto-discovered.

```bash
dap config init --portal https://dap-portal.example.com
```

What it does:

1. Probes the portal for an `X-Login-URL` header on an
   unauthenticated request. The header path contains the Keycloak
   realm UUID, which the CLI extracts.
2. Derives the orchestrator URL by substituting
   `dap-portal` -> `dap-orchestrator` (override with `--orchestrator`
   if the install uses a different convention).
3. Writes the config file.

## Logging in

```bash
dap auth login
```

This prompts for an admin username and password, runs the OIDC
authorisation code flow against the portal, and persists the
resulting session cookies to `~/.config/dap-cli/session-<cluster>.json`
(mode 0600). The same credentials that work in the portal UI work
here.

For scripted use, supply the username via flag and the password via
stdin or file. The password is NEVER accepted on the command line or
through environment variables:

```bash
# stdin (e.g. piped from `pass`)
pass show dap/admin | dap auth login --username admin --password-stdin

# file
dap auth login --username admin --password-file /run/secrets/dap_admin
```

The portal session is short-lived (1-2 hours typical). When a
subsequent command returns "session expired", re-run `dap auth login`.

## Onboarding Redfish endpoints

Any Redfish-speaking BMC is fair game: Dell iDRAC, Supermicro IPMI,
HPE iLO, Lenovo XCC. The orchestrator's `--vendor` label is free text
and the orchestrator does not validate it against a vocabulary.

Single endpoint. The BMC password is read via interactive hidden
prompt by default. Scripts can pipe via stdin or point at a file.
The value is NEVER accepted on the command line or through env
vars:

```bash
dap inventory onboard-bmc \
    --hostname node1.example.com \
    --bmc-ip 10.0.0.10 \
    --vendor Dell
# (prompts: BMC password for 'node1.example.com':)
```

For bulk onboarding, drive `dap inventory onboard-bmc` from a small
shell loop. The password comes from a managed file (one per host,
or one shared) read via `--bmc-password-file`. A simple input file
with one record per line:

```
# bmcs.txt: hostname bmc-ip vendor
node1.example.com 10.0.0.10 Dell
node2.example.com 10.0.0.11 Supermicro
node3.example.com 10.0.0.12 HPE
```

```bash
while read -r host ip vendor; do
    [[ "$host" == \#* ]] && continue # skip comments
    pass show "bmc/$host" | dap inventory onboard-bmc \
        --hostname "$host" \
        --bmc-ip "$ip" \
        --vendor "$vendor" \
        --bmc-password-stdin
done < bmcs.txt
```

The CLI looks up existing endpoints once at the top of every
invocation and matches on BMC IP, so re-running over the same list is
a no-op for already-registered BMCs.

## Configuration file

| field | meaning |
|--------------------|---------------------------------------------------------------|
| `name` | Short identifier used as a directory key for state files. |
| `portal_url` | Base URL of the portal UI / OIDC endpoint. |
| `orchestrator_url` | Base URL of the orchestrator REST API. |
| `realm` | Keycloak realm UUID (also the iam-mgmt org_id). |
| `org_id` | Same as `realm` on every install observed so far. |
| `ca_bundle` | Path to PEM file when the portal uses a private CA. |

## Environment variables

| Env var | Purpose |
|----------------------|---------------------------------------------------------------------------------------|
| `DAP_CREDS_AGE_FILE` | Optional path to an age-encrypted bundle that the credential resolver falls back to. |
| `DAP_AGE_IDENTITY` | Path to the age private key. Required when `DAP_CREDS_AGE_FILE` is set. |

**Secrets are never accepted on argv or through environment
variables.** Every CLI command that takes a secret value (passwords,
client secrets, BMC passwords, postgres passwords) uses the same
three channels:

1. **Interactive hidden prompt** (default, when stdin is a TTY).
2. ``--<name>-stdin`` (script).
3. ``--<name>-file PATH`` (managed file, whitespace trimmed).

The flag names follow a uniform pattern per command:

| Command | Secret | Stdin flag | File flag |
|------------------------------------------|------------------|------------------------|-----------------------|
| `dap auth login` | admin password | `--password-stdin` | `--password-file` |
| `dap auth import-client-credentials` | client_secret | `--client-secret-stdin`| `--client-secret-file`|
| `dap auth bootstrap-service-account` | template plaintext + pg password | `--template-plaintext-stdin` / `--pg-password-stdin` | `--template-plaintext-file` / `--pg-password-file` |
| `dap inventory onboard-bmc` | BMC password | `--bmc-password-stdin` | `--bmc-password-file` |
| `dap secret put` | secret value | `--value-stdin` | `--value-file` |

## Blueprints

The blueprint engine is the v3.1 API. Auth resolution prefers a
browser session (`dap auth login`) and falls back to a persisted
service-account client (`dap auth import-client-credentials`).

Upload a blueprint directory:

```bash
dap blueprint upload examples/hello --id hello
dap blueprint list
```

The blueprint id defaults to the source directory basename, override
with `--id`. Re-uploading an existing id PUTs a fresh revision; the
existing deployments keep running until uninstalled.

Deploy and run the install workflow:

```bash
dap blueprint deploy hello-1 --blueprint hello
dap blueprint deploy hello-2 --blueprint hello \
    --inputs '{"greeting":"different message"}'
dap blueprint deploy node1 --blueprint bmc-redfish \
    --inputs-file examples/bmc-redfish/inputs.example.yaml \
    --inputs '{"bmc_host":"10.0.0.10"}'
```

`--inputs` accepts inline JSON; `--inputs-file` accepts a JSON or
YAML file. When both are given the inline JSON overrides any
overlapping keys.

Stream events from the latest execution for a deployment:

```bash
dap blueprint logs hello-1
dap blueprint logs hello-1 --execution-id <uuid> # explicit
```

Tear down a deployment (drains node instances + removes record):

```bash
dap deployment uninstall hello-1 # drain
dap deployment delete hello-1 # remove record
```

Or, when uninstall is wedged, force the delete:

```bash
dap deployment delete hello-1 --force
```

Tear down the blueprint itself:

```bash
dap blueprint delete hello --force
```

Cold-start note: the first install in a fresh deployment provisions
an ansible-core venv + collections inside mgmtworker. Cold takes
8-15 minutes; subsequent runs reuse the venv and finish in 30-90s.

### Iterate fast with `dap blueprint reload`

The orchestrator caches the ansible venv per deployment id, so
re-running the playbook on the SAME deployment skips the cold
build:

```bash
# Edit blueprint or playbook locally...
dap blueprint delete hello --force # drop old revision
dap blueprint upload examples/hello --id hello # fresh upload
dap blueprint reload hello-1 # 30-90s, not 8-15 min
```

`reload` runs the ansible-plugin's built-in
`reload_ansible_playbook` workflow against the existing deployment.
Override `run_data` per call:

```bash
dap blueprint reload hello-1 \
    --parameters '{"run_data":{"greeting":"different message"}}'
```

The full delete + recreate cycle is only needed when the blueprint
schema changes (new inputs, new node types) or when the deployment
itself is broken. For day-to-day playbook iteration, `reload` is
the right loop.

## Beyond ansible: other blueprint plugins

ansible-plugin is the most flexible -- any Ansible playbook is a
blueprint -- but it pays a cold-start cost for the venv build. DAP
ships several plugins that target specific use cases without an
ansible round-trip:

| Plugin | Use case |
|---------------------------|-------------------------------------------------------------------------|
| `idrac-plugin` | Dell PowerEdge BMCs via native iDRAC API (faster than vendor-neutral Redfish via ansible) |
| `utilities-plugin` | HTTP REST calls, file/template rendering, sub-blueprint composition, intrinsic glue |
| `nativeedge-plugin` | vCenter VM lifecycle, deployment groups, NEO-specific node types |
| `edge-plugin` | Edge orchestration primitives (sites, devices, fleets) |
| `storage-plugin` | Storage class node types |
| `hzp-nativeedge-ece-discovery-plugin` | NEO discovery scanner |

List what is actually installed on your cluster:

```bash
dap blueprint list # blueprints already uploaded
# Plugin inventory is a v3.1 surface too -- if you need it,
# `curl -H "Cookie: session.id=<token>" .../api/v3.1/plugins` works.
```

Picking between plugins:

- **`ansible-plugin`** -- vendor-neutral, any Ansible module works. Cold
  start is the trade-off. Best for one-off operations against many
  endpoint types (Supermicro Redfish, HPE iLO, custom HTTP APIs).
- **`idrac-plugin`** -- only Dell PowerEdge. Faster, no venv build, but
  locked to the iDRAC API surface.
- **`utilities-plugin`** -- pure orchestrator-side primitives. No
  external process at all. Best for REST integrations + composing
  blueprints out of sub-blueprints (the `cloudify.nodes.Component`
  pattern).

You can also mix plugins in a single blueprint. A common pattern:
use `utilities-plugin` for orchestration glue + REST calls, and
delegate any host-side execution to `ansible-plugin` -- so the
cold-start penalty only kicks in on the nodes that need it.

## Plugins: build, upload, list, delete

`dap plugin` manages orchestrator plugins (`.wgn` archives). Source
trees can be built into wagons via a matched-ABI container so the
produced wagon loads on the mgmtworker regardless of the developer's
host architecture.

```bash
# Build a wagon from a plugin source directory. The container defaults
# to a manylinux2014_x86_64 image with cpython 3.11 to match the
# mgmtworker. Override with --container / --python-version / --platform
# or the DAP_PLUGIN_BUILD_* environment variables.
dap plugin build plugins/esxi
# building wagon from /repo/plugins/esxi (image=quay.io/pypa/manylinux2014_x86_64, py=311, platform=manylinux2014_x86_64) ...
# wagon built: /repo/plugins/esxi/dist/esxi_plugin-0.1.0-py311-none-manylinux2014_x86_64.wgn

# Upload the wagon.
dap plugin upload plugins/esxi/dist/esxi_plugin-*.wgn
# uploaded: id=<uuid> package_name=esxi-plugin version=0.1.0 state=uploaded

# List installed plugins.
dap plugin list

# Delete by id (404 is treated as success; use --force when a
# deployment still references the plugin).
dap plugin delete <plugin-id> --force
```

The upload contract is POST `/api/v3.1/plugins` with the wagon as the
raw request body and ``visibility`` as a query parameter. The
orchestrator extracts `plugin.yaml` from inside the wagon, so plugins
must include their yaml in the build (`wagon create --add-file
plugin.yaml`).

On a non-x86_64 host, register QEMU binfmt once before `dap plugin
build`:

```bash
docker run --privileged --rm tonistiigi/binfmt --install amd64
```

Bundled plugin sources live under `plugins/`. `plugins/esxi/` ships a
standalone-ESXi (no vCenter) driver that wraps `govc`; see its
`README.md` and `examples/`.

## Secrets

The DAP Secret store holds values encrypted server-side. Blueprints
reference them at execution time via `{ get_secret: <key> }`; the
deployment record holds only the key name.

Put a value. Default: interactive prompt with the input hidden
(like `sudo` or `ssh-add`). The value never appears on argv, in
shell history, or in any environment variable.

```bash
dap secret put dap_bmc_password
# (prompts: value for secret 'dap_bmc_password':)
```

For scripted runs, pipe via stdin:

```bash
pass show bmc/admin | dap secret put dap_bmc_password --value-stdin
```

Or read from a file (whitespace trimmed):

```bash
dap secret put dap_bmc_password --value-file /run/secrets/bmc
```

List keys (values are NEVER printed):

```bash
dap secret list
```

Show metadata for one key:

```bash
dap secret show dap_bmc_password
```

The `is_hidden_value: true` flag is set by default; the orchestrator
refuses to return the plaintext on GET even to admin clients. Pass
`--visible` to `dap secret put` to opt out (rarely useful).

Delete:

```bash
dap secret delete dap_bmc_password
```

## Advanced: bootstrap-service-account (chart-bug fallback)

On some DAP 2.0.0.1 installs the portal's OIDC authorisation callback
intermittently returns a 4xx that the portal nginx maps to a redirect
to dell.com. `dap auth login` will fail on those installs. As a
workaround, the CLI exposes `dap auth bootstrap-service-account`,
which sidesteps the portal session by provisioning an admin API
client directly in the iam-mgmt-svc postgres. This path requires
extra inputs:

- SSH access to the host that fronts the install-runner VM
  (`DAP_RUNNER_SSH_HOST`, `DAP_RUNNER_SSH_KEY` -- these are
  connection metadata, not secrets, so they remain env vars).
- The iam-mgmt-svc postgres superuser password -- read via
  interactive hidden prompt by default, or via
  `--pg-password-stdin` / `--pg-password-file`.
- An existing iam-mgmt-svc client whose plaintext is known
  (`--template-client-id <uuid>`) -- the plaintext value is read via
  interactive hidden prompt by default, or via
  `--template-plaintext-stdin` / `--template-plaintext-file`.

Example (file-based, suitable for CI):

```bash
dap auth bootstrap-service-account \
    --template-client-id 00000000-0000-0000-0000-000000000099 \
    --template-plaintext-file /run/secrets/template_plaintext \
    --pg-password-file /run/secrets/dapp_pg_super
```

See `docs/chart-bugs.md` for the upstream issue this works around.
Most operators never need this path -- prefer `dap auth login` or
`dap auth import-client-credentials`.
