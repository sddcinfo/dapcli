# nfs-export

Provision an NFS export with drift-aware reconciliation. Adding or
removing clients in inputs converges the live export's `clients` list
without recreating the export (export id is stable across drift).

```bash
dap blueprint upload examples/nfs-export --id ps-nfs
dap blueprint deploy ps-nfs-team1 --blueprint ps-nfs \
    --inputs host=onefs.example.com \
    --inputs export_path=/ifs/dap/nfs-team1
dap deployment outputs ps-nfs-team1
```

Mount from a Linux client:

```bash
sudo mkdir -p /mnt/nfs-team1
sudo mount -t nfs onefs.example.com:/ifs/dap/nfs-team1 /mnt/nfs-team1
```
