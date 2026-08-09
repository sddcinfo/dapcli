# cluster-info

Single-cluster probe. Publishes identity, version, node count, and
network/SmartConnect facts as deployment outputs. The smallest unit
that proves the PowerScale plugin's auth dance reaches the cluster.

```bash
dap secret put dap_powerscale_password # the cluster's admin password
dap blueprint upload examples/cluster-info --id ps-cluster-info
dap blueprint deploy ps-cluster-info-1 --blueprint ps-cluster-info \
    --inputs host=onefs.example.com
dap deployment outputs ps-cluster-info-1
```

Expected output for the `psf` simulator cluster:

```json
{
  "cluster_name": "psf",
  "onefs_version": "9.14.0.0",
  "node_count": 6,
  "external_ips": ["192.168.3.40", ..., "192.168.3.45"],
  "smartconnect_zone": "onefs.example.com"
}
```
