# examples/hello

Smallest possible DAP blueprint. Runs an Ansible playbook from
inside the orchestrator's mgmtworker pod, captures one fact, and
surfaces it as a deployment runtime property.

## Files

- `blueprint.yaml` -- the DAP blueprint (DSL 1.5, ansible-plugin)
- `playbook.yaml` -- the two-task Ansible playbook

## Run

```
dap blueprint upload examples/hello --id hello
dap blueprint deploy hello-1 --blueprint hello
dap blueprint logs hello-1
```

Expected on success:
- `hello-1` deployment created from blueprint `hello`.
- `install` execution terminates.
- The playbook's `debug` and `set_fact` output is visible in the
  event stream surfaced by `dap blueprint logs hello-1`. The
  captured `dap_hello_greeting` value appears under
  `ansible_facts` in the event payload.

The node template enables `store_facts: true` so the
ansible-plugin's poststart hook attempts to push the cacheable
fact onto the deployment's runtime_properties. The exact mapping
behaviour is plugin-version-dependent; the canonical place to
observe the captured fact is the events stream above.

## Cold-start time

The orchestrator provisions a fresh ansible-core venv + collections
inside its mgmtworker pod the first time an ansible-plugin blueprint
is deployed. Cold runs take 8-15 minutes; subsequent runs reuse the
venv and finish in 30-90 seconds.

## Override the greeting

```
dap blueprint deploy hello-2 --blueprint hello \
    --inputs '{"greeting":"different message"}'
```

## Cleanup

```
dap deployment uninstall hello-1
dap deployment delete hello-1
dap blueprint delete hello --force
```

Or, when `uninstall` itself is wedged, force the deployment delete:

```
dap deployment delete hello-1 --force
dap blueprint delete hello --force
```
