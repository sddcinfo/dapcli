# host-info

Single-node blueprint that probes an ESXi host and records its version,
build, API type, and full VM inventory as runtime properties.

```bash
dap secret put dap_esxi_password
dap blueprint upload examples/host-info --id esxi-host-info
dap blueprint deploy esxi-host-info-1 --blueprint esxi-host-info \
    --inputs host=<esxi-fqdn>
```

The outputs include `vms`, an array of `{name, moid, power_state, cpu,
memory_mb, guest_id}` records pulled live from the host.
