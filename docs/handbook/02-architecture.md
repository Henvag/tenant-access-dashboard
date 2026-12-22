# 2. Architecture

## The whole picture

```
Visitor
  │ HTTPS
  ▼
Cloudflare (DNS, proxy, SSL, analytics, rate limits)
  │
  ├── edge Worker "tenant-access-edge": public pages only, served from a stored copy
  │
  └── Render web service "tenant-access-dashboard-eu" (one Docker container)
        ├── FastAPI backend (Python 3.12)
        ├── React frontend (built into the same image, same origin)
        ├── background tasks: webhooks sender, account provisioning worker (Slack, Zoom)
        │
        ├── SQL ──▶ Neon Postgres 16 (row-level security per company)
        ├── Google / Microsoft Entra (people sign in to us)
        ├── Cloudflare Workers AI (Ask)
        └── Stripe (billing)

Demo apps on Render: "tenant-access-grafana", "tenant-access-outline" (+ Redis)
They sign in through the dashboard as OpenID Connect clients.
```

The dashboard and its database are in Frankfurt (Render Frankfurt, Neon aws-eu-central-1)
since 2026-12-22, so the database is close to the server. The Grafana and Outline demos and
Outline's own database are still in Oregon, USA.

## Parts

| Part | What it does | Code |
| --- | --- | --- |
| Backend | API, sign-in, OIDC and SAML provider, MCP server, workers | `backend/app/` |
| Frontend | Dashboard, landing page, privacy/terms/DPA pages, guides | `frontend/src/` |
| Migrations | Database schema, one file per change, numbered | `backend/alembic/versions/` |
| Edge Worker | Serves public pages while Render sleeps | `cloudflare/edge/` |
| Product film | 25 second landing film and Ask clip (HyperFrames) | `film/` |
| Infra | Render Blueprint, optional Terraform, paused Fly config | `render.yaml`, `infra/`, `fly.toml` |
| CI | Tests, frontend build, Docker build on every push | `.github/workflows/ci.yml` |

### Backend folders

| Folder | What |
| --- | --- |
| `api/` | HTTP routes, one file per area (users, apps, audit, billing, oauth, saml, ai_tools...) |
| `auth/` | Sign-in with Google/Microsoft, RLS helper, audit writing, hash chain, deletion, partners |
| `oauth/` | Being an OIDC provider: signing keys, codes, back-channel logout, sign-out connectors |
| `saml/` | Being a SAML identity provider: certificates, signed responses |
| `provisioning/` | Account provisioning and its queue worker. One connector per app: `scim.py` (Slack), `zoom.py` |
| `webhooks/` | Outgoing webhooks, signed with Standard Webhooks, and the sender |
| `mcp/` | MCP server at `/mcp`, its OAuth, and output cleaning |
| `ai_tools/` | AI tool tokens and the approval queue for deactivations |
| `agents/` | Ask: building the workspace context and calling the model |
| `billing/` | Plans and Stripe |
| `demo.py` | The read-only demo company |
| `preflight.py`, `rls_guard.py` | Start-up checks (see below) |
| `safe_http.py` | Outbound calls to addresses admins type in, with private-address blocking |

## How company isolation works

Every company's rows carry a `tenant_id`. Postgres row-level security (RLS) only shows
rows for the company set on the current transaction (`app.tenant_id`). Queries also
filter on `tenant_id` in code, so a mistake in one place is not a leak on its own.

RLS is skipped by superusers and roles with `BYPASSRLS`, so production uses two
database roles:

- `DATABASE_URL`: role `tenant_app`, no bypass. The app runs as this.
- `MIGRATION_DATABASE_URL`: role `neondb_owner`. Only for migrations.

The app refuses to start in production if its role can bypass RLS. See
[ops.md, Database roles](../ops.md#database-roles).

## How a sign-in works

1. A person picks Google or Microsoft. Only a verified email counts.
2. The email's domain decides the company. Gmail/Outlook-type addresses get a private
   workspace each.
3. A signed session cookie holds the person and company. It ends 12 hours after the
   sign-in, or at sign-out (the server remembers signed-out sessions).
4. When an app (Grafana, Slack) sends the person to us, we check the session, the
   company, whether they are switched off, and the app's access rule, then issue an
   OIDC token or a signed SAML response. Every result is audited.

The full version, with the security reasons, is in the [README](../../README.md#sign-in---tenant).

## Start-up and migrations

`start.sh` runs `python -m app.preflight` before anything else. It only lets
Alembic migrate after the new version has shown it can start, and it starts without
migrating if the database is ahead (after a rollback). Details in
[ops.md, Ops habits](../ops.md#ops-habits) and [3. Deploy](03-run-deploy-rollback.md).

## Background work

Three tasks run inside the web process. Two send queued work:

- **Webhooks** (`webhook_outbox`), switch off with `WEBHOOKS_WORKER_ENABLED=false`.
- **Account provisioning, Slack and Zoom** (`provision_outbox`), switch off with
  `PROVISIONING_WORKER_ENABLED=false`.

They do not poll. Each one checks its outbox when the process starts, right after a
request commits new work (a "doorbell", `app/background.py`), when the earliest retry
falls due, and otherwise only every 6 hours. This lets Neon scale to zero while the server
is up; see [Neon compute allowance](04-runbooks.md#neon-email-compute-allowance-used-80--100).
Anything new that queues work must ring the matching doorbell
(`webhooks_doorbell` / `provisioning_doorbell` `.ring_after_commit(session)`).

`/health` never touches the database either (Render calls it every 5 seconds). Use
`/health/db` to check the database.

A third task, **retention** (`app/auth/retention.py`, `AUDIT_RETENTION_ENABLED`), deletes
audit events older than 12 months and webhook deliveries older than 30 days. It runs a
minute after start-up, when the database is awake anyway, and then once a day.

The two outbox tasks retry for about 7 hours. While Render sleeps, nothing is sent; queued work goes out
when it wakes. If the service ever runs more than one instance, keep each worker on in
only one of them.

## AI parts

- **Ask**: questions go to Cloudflare Workers AI (model in `ASK_BUILTIN_MODEL`, default
  Gemma 4). The context is built per question from rows the asker may see. Daily caps
  per plan. A company can use its own paid Gemini key instead. Nothing is stored.
- **MCP server** at `POST /mcp`: read tools `list_people`, `get_person`, `list_apps`,
  `access_review`, `read_audit_log`, `check_audit_chain`, `offboarding_status`,
  `list_my_requests` (`app/mcp/review.py` for the newer ones), write tools
  `deactivate_user` and, opt-in per token, `reactivate_user`, `grant_app_access` and
  `remove_app_access` (`app/mcp/access.py`), and prompts in `app/mcp/prompts.py`. Sign-in by OAuth (with dynamic client registration) or by a token
  made under AI tools. Changes wait for an admin to approve them (`ai_tool_requests`,
  `app/ai_tools/requests.py`); only deactivation can skip that, if the owner turned
  approval off. See [mcp.md](../mcp.md).

## Environment variables

Set on the Render dashboard service. Names only, values are never in git. See
`render.yaml` and `backend/app/config.py`.

| Name | What |
| --- | --- |
| `ENVIRONMENT` | `production` on Render |
| `DATABASE_URL` | Neon, `tenant_app` role, direct (not pooled) URL |
| `MIGRATION_DATABASE_URL` | Neon, owner role, for migrations only |
| `SESSION_SECRET` | Signs session cookies |
| `DATA_ENCRYPTION_KEY` | Encrypts stored keys and tokens (AI keys, connector logins, Slack token, Zoom keys, webhook secrets) |
| `PUBLIC_BASE_URL` | `https://tenantaccess.me` |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Google sign-in |
| `ENTRA_CLIENT_ID`, `ENTRA_CLIENT_SECRET`, `ENTRA_TENANT_ID` | Microsoft sign-in (`common`) |
| `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_AI_TOKEN` | Ask on Workers AI |
| `ASK_BUILTIN_MODEL` | Optional, Workers AI model name |
| `STRIPE_*` | Billing, see [billing.md](../billing.md) |
| `OPENAI_APPS_CHALLENGE` | Optional, for the OpenAI directory check |
| `DEMO_ENABLED` | Turns the demo company on or off (on by default) |
| `WEBHOOKS_WORKER_ENABLED`, `PROVISIONING_WORKER_ENABLED` | Background workers |
| `AUDIT_RETENTION_ENABLED` | Automatic deletion of old audit events (on by default) |
