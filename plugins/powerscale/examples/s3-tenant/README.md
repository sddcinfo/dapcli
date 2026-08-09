# s3-tenant

Provision a complete S3 tenant: an isolated local user, a bucket owned
by that user, and an S3 access key for the bucket.

**Secret handling -- load-bearing:**

- The minted `secret_key` value is **NEVER** placed in `runtime_properties`
  or surfaced as a deployment output. DAP's
  `/api/v3.1/node-instances` endpoint returns `runtime_properties`
  verbatim to anyone with deployment-read; pretending `sensitive: true`
  is enough would leak every minted key.
- Instead, the plugin writes the value into a **DAP Secret** under a
  stable name and publishes only the **secret KEY name** as an output.
- Consumers retrieve the secret with `{get_secret: <name>}` from their
  own blueprints. The value never appears in a deployment record.

## S3 service prerequisite

The plugin **does not own** the cluster-global S3 service toggle. If
`/platform/16/protocols/s3/settings/global` shows `service: false`,
this blueprint fails closed with a clear error. Enable S3 once,
out-of-band:

```bash
# Option 1: via SSH
ssh root@<any-node> "isi services -a s3 enable"

# Option 2: via PAPI (admin session+CSRF)
# PUT /platform/16/protocols/s3/settings/global {"settings": {"service": true}}
```

## Deploy

```bash
dap secret put dap_powerscale_password # cluster admin password
dap secret put dap_powerscale_tenant1_password # tenant user initial password

dap blueprint upload examples/s3-tenant --id ps-s3
dap blueprint deploy ps-s3-tenant1 --blueprint ps-s3 \
    --inputs host=onefs.example.com \
    --inputs tenant_username=tenant1 \
    --inputs bucket_name=dap-smoke-1 \
    --inputs bucket_path=/ifs/dap/buckets/dap-smoke-1
```

## Consume

The output names you care about:

```bash
dap deployment outputs ps-s3-tenant1
# {
# "access_id": "1_tenant1_accid",
# "secret_access_key_secret_name": "s3_<deploy>_<inst>_secret_access_key",
# "s3_endpoint": "https://onefs.example.com:9021",
# "bucket_name": "dap-smoke-1",
# "principal_username": "tenant1"
# }
```

Pull the secret explicitly (one-shot, do not script around it):

```bash
ACCESS_ID=$(dap deployment outputs ps-s3-tenant1 -o access_id)
SECRET_NAME=$(dap deployment outputs ps-s3-tenant1 -o secret_access_key_secret_name)
SECRET_KEY=$(dap secret get "$SECRET_NAME")

AWS_ACCESS_KEY_ID="$ACCESS_ID" \
AWS_SECRET_ACCESS_KEY="$SECRET_KEY" \
aws --endpoint-url https://onefs.example.com:9021 \
    s3 ls s3://dap-smoke-1/
```

## Rotate

```bash
dap blueprint execute ps-s3-tenant1 rotate_s3_keys
```

This does a single `POST /platform/16/protocols/s3/keys/<user>` --
server-side rotation. The `access_id` does **not** change, the
`secret_access_key_secret_name` does **not** change; OneFS keeps the
prior `secret_key` valid for the cluster-configured grace window
(~600s by default). The DAP Secret value is updated in place, so
consumer blueprints using `{get_secret: ...}` pick up the new value on
their next read without any redeploy.

## Cluster-admin privilege scope

The plugin authenticates to OneFS as the **cluster admin** to mint keys
for any named user. This is the SystemAdmin role boundary inherent to
the `/platform/16/protocols/s3/keys/{user}` admin endpoint -- consumers
of this blueprint must trust that the operator running it has admin on
the cluster. Tenant isolation is at the OneFS user/role + access-zone
layer, not at the orchestrator boundary.
