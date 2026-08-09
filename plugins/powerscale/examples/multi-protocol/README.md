# multi-protocol

Exposes one PowerScale path through SMB, NFS, and S3 simultaneously.
Useful when one team writes via one protocol and another team reads
via a different one (common in ML pipelines, video workflows, etc.).

```bash
dap secret put dap_powerscale_password
dap secret put dap_powerscale_ml_tenant_password

dap blueprint upload examples/multi-protocol --id ps-multi
dap blueprint deploy ps-multi-ml --blueprint ps-multi \
    --inputs host=onefs.example.com \
    --inputs base_name=ml-staging \
    --inputs base_path=/ifs/dap/ml/staging \
    --inputs tenant_username=ml-tenant
```

All three protocols converge on the same `/ifs/...` directory. SMB +
NFS clients see real-time peer writes. The S3 bucket is rooted at the
same path; objects written via S3 land as files under the same
directory tree.

S3 secret retrieval follows the same pattern as `examples/s3-tenant/`:
the value lives in the DAP Secret store under
`s3_secret_access_key_secret_name`, never in deployment outputs.
