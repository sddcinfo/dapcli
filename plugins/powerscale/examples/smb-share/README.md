# smb-share

Provision an SMB share with drift-aware reconciliation. Re-running
`install` with mutated `read_only`, `permissions`, or `description`
converges the live share without duplicating or orphaning anything.

```bash
dap secret put dap_powerscale_password
dap blueprint upload examples/smb-share --id ps-smb
dap blueprint deploy ps-smb-team1 --blueprint ps-smb \
    --inputs host=onefs.example.com \
    --inputs share_name=team1 \
    --inputs share_path=/ifs/dap/team1
```

Mount from a client (Linux):

```bash
sudo mount -t cifs //onefs.example.com/team1 /mnt/team1 \
    -o vers=3.0,username=dap-user
```

Drift test:

```bash
# Mutate read_only and redeploy -- plugin issues only the delta PUT
dap blueprint execute ps-smb-team1 install --inputs read_only=true
```
