# Upstream chart bugs in DAP 2.0.0.1

A running list of behaviour that `dap-cli` works around while the
upstream fix lands. Each entry is self-contained: what the operator
observes, the diagnosis, the workaround in this CLI, and what to file
with Dell.

## #1: `dsp-iam-session-svc` sends an unsupported grant_type to the on-prem token-svc

**Observation.** After completing the OIDC code-flow login against
Keycloak, the browser callback handler returns a 4xx, the portal's
nginx maps it via its `error_page` directive to a 302 to dell.com, and
the operator lands on a marketing page instead of the portal home.

**Diagnosis.** `dsp-iam-session-svc` handles `/api/v2/auth/callback`
by calling the on-prem `dsp-iam-token-svc` at `/api/v1/oidc/token` to
mint a session-scoped token. That outbound call uses a grant_type that
the on-prem token-svc rejects:

```
{"http_status_code":400,"messages":[{"severity":"ERROR",
  "code":"0x0001050004","message":"invalid grant type"}]}
```

The 400 propagates up through the session-svc, nginx catches the 4xx,
and the configured `error_page` redirects to dell.com. Net effect: the
portal admin login is intermittently broken whenever the session-svc
side hits this path.

**Workaround in dap-cli.** `dap auth bootstrap-service-account` skips
the broken browser flow entirely. It clones an internal service
account's password hash to create an admin-roled API client directly,
which is then used by every subsequent automation call to mint tokens
via `/api/v1/oidc/token` (a path that works fine when called by a
properly-registered client).

**Fix to file with Dell.** `dsp-iam-session-svc`'s outbound token
request must use `grant_type=client_credentials` (the only grant the
on-prem token-svc supports). Likely a missing helm value or a typo'd
config key in the session-svc deployment manifest.

## #2: `iam_mgmt_svc.roles` is empty for the customer realm on a fresh install

**Observation.** Attempting to create a new admin client via the
internal `POST /internal/api/v1/iam/clients` endpoint with admin role
IDs fails with `400`:

```
{"http_status_code":400,"messages":[{"code":"0x0001030000",
  "message":"Failed to get roles: one or more role ids do not exist"}]}
```

The role IDs passed do exist in Keycloak (they show up in
`/internal/api/v1/iam/users` as roles already assigned to the admin
user), but they are not in `iam_mgmt_svc.roles` for the customer
org_id.

**Diagnosis.** On a fresh install, `iam_mgmt_svc.roles` only contains
the vendor-org rows (`hzp`, `dell_technologies`). The customer realm
has zero role rows. `POST /internal/api/v1/iam/clients` requires
`role_ids` to be present in the request's org scope, so even a direct
internal call cannot assign customer admin roles to a new client. This
may be intentional (Dell expects the operator to use the portal UI,
which would create the rows on-demand) or it may be a missing
migration.

**Workaround in dap-cli.** The bootstrap helper INSERTs the missing
customer-realm Administrator role row in the same transaction that
inserts the new client and the `client_roles` link, so all three rows
appear atomically. Idempotent: re-running is a no-op once the rows are
present.

**Fix to file with Dell.** Confirm the intent. If every customer realm
should have its admin role pre-seeded at install time, the missing
migration step should be surfaced. If it is meant to be created on
first portal-UI interaction, the expectation should be documented.
