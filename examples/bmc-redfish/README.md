# examples/bmc-redfish

Drive any vendor-neutral DMTF Redfish 1.4+ BMC (Supermicro, HPE
iLO, Lenovo XClarity, Dell iDRAC) through the DAP orchestrator.
The BMC password lives in the DAP Secret store, server-side
encrypted; the deployment record holds only the secret key name.

## Files

- `blueprint.yaml` -- DAP blueprint (DSL 1.5, ansible-plugin)
- `playbook.yaml` -- vendor-neutral Redfish playbook
- `inputs.example.yaml` -- sample inputs (host, action, etc.)

## Run

```
# 1. Store the BMC password as a DAP Secret. Default: interactive
# prompt with input hidden. Scripts can pipe via stdin or read
# from a file. The plaintext value NEVER appears on argv or
# in environment variables.
dap secret put dap_bmc_password
# (prompts: value for secret 'dap_bmc_password':)
#
# Scripted alternatives:
# pass show bmc/admin | dap secret put dap_bmc_password --value-stdin
# dap secret put dap_bmc_password --value-file /run/secrets/bmc

# 2. Upload the blueprint.
dap blueprint upload examples/bmc-redfish --id bmc-redfish

# 3. Deploy + run the default action (get_systems).
dap blueprint deploy node1 --blueprint bmc-redfish \
    --inputs '{"bmc_host":"10.0.0.10","action":"get_systems"}'

# 4. Stream the install events.
dap blueprint logs node1
```

Expected on success: `node1` deployment created, `install` execution
terminates, `dap_redfish_systems` runtime property populated with the
BMC's manufacturer / model / BIOS version / serial number / power
state.

## Run other actions

```
dap blueprint deploy node1-poweron --blueprint bmc-redfish \
    --inputs '{"bmc_host":"10.0.0.10","action":"power_on"}'
```

Supported `action` values: `get_systems`, `get_managers`,
`get_chassis`, `power_on`, `power_off`, `power_forceoff`,
`power_restart`, `graceful_restart`, `set_boot_dev_pxe`,
`set_boot_dev_hdd`, `set_boot_dev_cd`.

## Secrets contract

| Secret | Storage | Travels via |
|---|---|---|
| Admin client_secret | `~/.config/dap-cli/api-client.json` (mode 0600) | httpx body to `/api/v1/oidc/token` |
| BMC password | DAP Secret store (encrypted, `is_hidden_value=true`) | `{ get_secret: ... }` at execution time |
| Bearer JWT | in-memory (httpx cookie jar) | `Cookie: session.id=<jwt>` header |

`dap secret put` accepts the value via three channels, ranked by
safety: interactive hidden prompt (default), stdin (`--value-stdin`),
or file (`--value-file PATH`). The CLI never accepts the value on
argv or through environment variables. `dap secret show <key>`
returns metadata only -- the orchestrator's `is_hidden_value=true`
flag means the REST API itself refuses to return the plaintext,
even to admin clients.

## Cleanup

```
dap deployment uninstall node1
dap deployment delete node1
dap blueprint delete bmc-redfish --force
dap secret delete dap_bmc_password
```

When the install workflow failed before completing (so there is
nothing to uninstall), force-delete:

```
dap deployment delete node1 --force
dap blueprint delete bmc-redfish --force
dap secret delete dap_bmc_password
```
