# snapshot-policy

Create a named snapshot of a PowerScale directory. Re-deploying with
the same name adopts the existing snapshot (no duplicate, no error).
Uninstall deletes it.

```bash
dap blueprint upload examples/snapshot-policy --id ps-snap
dap blueprint deploy ps-snap-team1 --blueprint ps-snap \
    --inputs host=onefs.example.com \
    --inputs snapshot_path=/ifs/dap/team1 \
    --inputs snapshot_name=dap-team1-2026-05-21
```

The snapshot is mounted automatically by OneFS at:

```
/ifs/.snapshot/dap-team1-2026-05-21/
```

To restore an individual file, copy from the snapshot path. There is
no `revert_snapshot` workflow in v1 because OneFS PAPI does not expose
a first-class restore endpoint.
