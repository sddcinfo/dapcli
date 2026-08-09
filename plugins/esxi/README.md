# esxi-plugin

DAP / Cloudify plugin that manages VM lifecycle on a standalone ESXi host
(no vCenter required) by invoking a vendored
[`govc`](https://github.com/vmware/govmomi) binary.

## Node types

| Node type | Purpose |
|-----------------------|------------------------------------------------------------------|
| `esxi.nodes.Host` | Connection target. Probes `govc about` on create. |
| `esxi.nodes.VM` | VM lifecycle (`import.ova`, power, delete). |
| `esxi.nodes.Snapshot` | Per-VM snapshot create/delete; revert via top-level workflow. |

Relationships:
- `esxi.nodes.VM` `connected_to` `esxi.nodes.Host`
- `esxi.nodes.Snapshot` `contained_in` `esxi.nodes.VM`

## Standalone-ESXi scope

The plugin targets ESXi's HostAgent API directly. Features that require
vCenter are out of scope: DRS, HA, vMotion, distributed virtual switches,
the vSphere Tags API, and Content Libraries.

## Build

```bash
dap plugin build .
```

`dap plugin build` runs the wagon toolchain inside a `manylinux2014_x86_64`
container so the produced wagon's Python ABI tag matches the DAP
mgmtworker. On a non-x86_64 host, register QEMU first:

```bash
docker run --privileged --rm tonistiigi/binfmt --install amd64
```

The built wagon lands in `dist/`:

```
dist/
├── esxi_plugin-0.1.0-py311-none-manylinux2014_x86_64.wgn
└── plugin.yaml
```

## Install into DAP

```bash
dap plugin upload dist/esxi_plugin-*.wgn
```

## Hello-host blueprint

`examples/host-info/` is a single-Host blueprint. It probes the ESXi host
and records the version, build, API type, and full VM inventory as
runtime properties.

```bash
dap secret put dap_esxi_password
dap blueprint upload examples/host-info --id esxi-host-info
dap blueprint deploy esxi-host-info-1 --blueprint esxi-host-info \
    --inputs host=<esxi-fqdn>
```

## Tests

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[test]'
.venv/bin/pytest
```

## License

MIT. See `LICENSE`.
