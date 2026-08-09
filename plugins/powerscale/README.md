# powerscale-plugin

DAP / Cloudify plugin that manages Dell PowerScale (OneFS) resources
through the cluster's Platform API (PAPI). Authenticates with the
session+CSRF dance OneFS requires; performs drift-aware reconciliation
on every mutating operation so re-deploying a blueprint converges the
cluster instead of creating duplicates.

## Node types

| Node type | Purpose |
|----------------------------------------|------------------------------------------------------------------------|
| `powerscale.nodes.Cluster` | Connection target. Probes identity + version + nodes on create. |
| `powerscale.nodes.MonitorUser` | Local user + AuditAdmin role bind. Drift-aware `enabled` flag. |
| `powerscale.nodes.AccessZone` | Read-only adopter (v1). |
| `powerscale.nodes.SmartConnectPool` | Read-only adopter (v1). |
| `powerscale.nodes.S3Service` | Precondition validator. Plugin does not own the cluster-global toggle. |
| `powerscale.nodes.S3User` | Local user + role bind. Used as the S3 principal. |
| `powerscale.nodes.SmbShare` | Full drift-aware CRUD (ACL set-semantics). |
| `powerscale.nodes.NfsExport` | Full drift-aware CRUD; export keyed by numeric id. |
| `powerscale.nodes.S3Bucket` | Full drift-aware CRUD (ACL set-semantics). |
| `powerscale.nodes.S3AccessKey` | Secret-bearing. Mints via admin endpoint; persists value to DAP Secret store. |
| `powerscale.nodes.Snapshot` | Adopt-or-create; snapshots are immutable post-create. |
| `powerscale.nodes.Quota` | Full drift-aware CRUD on thresholds. |

## Workflows

| Workflow | What it does |
|---------------------|-------------------------------------------------------------------------|
| `rotate_s3_keys` | Single `POST /keys/{user}` server-side rotate. Stable access_id + DAP secret name; OneFS keeps old key valid for the cluster grace window (~600s). |
| `audit_cluster` | Pulls events + license + node health into `runtime_properties.last_audit`. |

## Relationship contract

| Source | Relationship | Target |
|------------------------------|---------------------------------------------|--------------------------------|
| Every resource node | `cloudify.relationships.connected_to` | `powerscale.nodes.Cluster` |
| `SmbShare` / `NfsExport` | (optional) `connected_to` | `powerscale.nodes.AccessZone` |
| `S3Bucket` / `S3AccessKey` | `cloudify.relationships.depends_on` | `powerscale.nodes.S3Service` |
| `S3AccessKey` | `cloudify.relationships.depends_on` | `powerscale.nodes.S3User` |

## Build

```bash
dap plugin build .
```

`dap plugin build` runs the wagon toolchain inside a `manylinux2014_x86_64`
container so the produced wagon's Python ABI tag (cp311) matches the
DAP mgmtworker. The built wagon lands in `dist/`:

```
dist/
├── powerscale_plugin-0.1.0-py311-none-manylinux2014_x86_64.wgn
└── plugin.yaml
```

The `dapo plugin build .` command does the same via the on-prem
dap-runner Incus VM (cross-arch build off the operator's box).

## Install into DAP

```bash
dap plugin upload dist/powerscale_plugin-*.wgn
```

## Quickstart

```bash
dap secret put dap_powerscale_password
dap blueprint upload examples/cluster-info --id ps-cluster-info
dap blueprint deploy ps-cluster-info-1 --blueprint ps-cluster-info \
    --inputs host=<smartconnect-fqdn>
dap deployment outputs ps-cluster-info-1
```

The deployment record never carries the plaintext cluster password.
Minted S3 secrets are stored in the DAP Secret store under a stable
name and consumed via `{get_secret: <name>}`; the value never appears
in deployment outputs or `runtime_properties` (regression-tested).

See `examples/` for SMB / NFS / S3 / multi-protocol / snapshot
patterns.

## Tests

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest # unit suite, no cluster needed
ruff check src/ tests/

# Destructive integration test against a real cluster:
POWERSCALE_LIVE=1 \
PSF_HOST=<ip> PSF_USER=admin PSF_PASS=<pw> \
.venv/bin/pytest tests/test_live_integration.py -v
```

## Verified PAPI surface

This plugin's endpoint choices were probed against a live OneFS 9.14.0.0
cluster (`/platform/latest = 25`). Notable surface choices that
differ from older docs:

| Resource | Path version |
|----------------------|------------------------------------------------------|
| SMB shares | `/platform/7/protocols/smb/shares` |
| NFS exports | `/platform/4/protocols/nfs/exports` (numeric id) |
| S3 settings global | `/platform/16/protocols/s3/settings/global` |
| S3 buckets | `/platform/16/protocols/s3/buckets` |
| S3 keys (admin) | `/platform/16/protocols/s3/keys/{user}` |
| Snapshots | `/platform/14/snapshot/snapshots` |
| Quotas | `/platform/14/quota/quotas` |
| Auth users / roles | `/platform/15/auth/{users,roles}` |
| License | `/platform/15/license/licenses` |
| Events | `/platform/3/event/eventgroup-occurrences` (GET) |

Schema gotcha: `POST /platform/15/auth/users` rejects the
`full_name` field. The plugin builds bodies as a closed set; tests
assert the constraint.

## Out of scope (v1)

- `revert_snapshot` workflow -- OneFS PAPI has no `snapshot/restore`
  resource. Tracked for v1.1 once the SnapRevert job surface is probed.
- SyncIQ replication -- needs a second cluster.
- HDFS protocol, SmartPools tiering, SmartLock WORM, AD/LDAP auth
  providers -- see plan's "Out of scope" section.

## License

MIT. See `LICENSE`.
