# How I'd run this in production (and what I'm defending against)

Short version of how I think about operating this app. The live demos are free-tier; the habits below are what I'd keep if this were a real customer-facing tenant portal.

## Trust boundaries

```
Browser ──HTTPS──▶ App (FastAPI + React, one origin)
                      │
                      ├── session cookie (HttpOnly, SameSite=Lax, Secure in prod)
                      ├── OIDC code flow ──▶ Google / Entra        (we are the client)
                      ├── /oauth/* ◀── Grafana & other apps        (we are the provider)
                      └── SQL ──▶ Postgres (FORCE RLS on tenant tables)
```

- **Tenant isolation** lives in Postgres RLS (`app.tenant_id`), not only in Python `WHERE` clauses. A missing filter in app code should still return nothing.
- **Identity** is delegated to Google / Entra. We store `idp` + `oidc_sub`, not passwords. Email domain maps the user to a tenant.
- **Session** is a signed cookie carrying `user_id` / `tenant_id` / `role`, valid for 12 hours from the sign-in (`SESSION_MAX_AGE_SECONDS`; Starlette's default is 14 days). Signing out puts a hash of the session in `ended_sessions`, so copies of the cookie stop working too. Disabled users are rechecked on every request. Secret stays in env (`SESSION_SECRET`); Render generates it.
- **Stored AI keys** are encrypted with `DATA_ENCRYPTION_KEY`, not the session secret, so rotating one doesn't break or expose the other. Values from before the split still decrypt.

## What I already do

| Control | Where |
| --- | --- |
| FORCE RLS on `users`, `audit_events`, `oauth_clients`, `app_grants`, `oauth_codes` | Alembic migrations |
| Provider: PKCE S256 when sent (optional for confidential clients; Outline omits it), codes hashed + single-use + 60 s TTL, client secrets hashed, exact redirect match | `app/oauth/service.py`, `api/oauth.py` |
| Provider: RS256 keys in Postgres, JWKS published, retired keys kept 24 h | `app/oauth/keys.py` |
| App sign-ins and denials audited with the reason (`app_login`, `app_login_denied`) | `audit_events.details` |
| OIDC redirect URI is server-configured (not user input) | `config.py` / Authlib |
| CORS allowlist + credentials only for our origins | `main.py` |
| Secure cookies in production | `SessionMiddleware` (`https_only`) |
| Failed + successful sign-ins audited per tenant; access disable/enable audited | `audit_events` |
| JSON logs + `X-Request-ID` | observability middleware |
| `/health` is liveness only (Render probes it every 5 s); `/health/db` checks the DB | `GET /health`, `GET /health/db` |
| Secrets via env / platform secret stores, not git | Render Blueprint, Fly secrets, `.env` gitignored |
| Basic browser hardening headers | `SecurityHeadersMiddleware` |
| Real visitor IP: `CF-Connecting-IP` only when the connecting peer is a Cloudflare edge, so direct calls to the Render origin can't fake it | `app/http_client.py` → audit, rate limits |
| Per-IP sliding-window limits on `/auth/login`, `/auth/callback`, `/oauth/token` | `app/rate_limit.py` (in-process) |

## Threats I care about here

1. **Cross-tenant data leak**: mitigated by FORCE RLS + CI tests as a non-superuser. Superuser DB access bypasses RLS; production app DB roles must not be superuser.
2. **OIDC / redirect abuse**: redirect URI is fixed per host (`RENDER_EXTERNAL_URL` / `PUBLIC_BASE_URL`). Both production URLs must be registered at the IdP.
3. **Session theft**: HttpOnly + Secure + HTTPS-only hosts. Still vulnerable to XSS in our own origin; keep the SPA dependency surface small and avoid `eval`-style patterns.
4. **Credential stuffing / login spam**: in-app per-IP limits (30/min on auth, 60/min on token). Optional Cloudflare edge rules on top; see [`docs/cloudflare.md`](cloudflare.md). Multi-instance deploys would need a shared store (Redis) for the counters.
5. **Identity conflict** (same email+IdP, different `sub`): we reject and audit rather than silently merge. That's intentional.
6. **Stale access**: owners and admins can disable users in People; login and existing sessions are rejected (`user_disabled`). The company **owner** (first user on the tenant) can promote/demote admins; promoted admins can only disable members. You can't disable yourself, the owner, or the last active admin.
7. **Public `/health` and `/health/db`**: `/health` never touches the DB (so Neon can scale to zero); `/health/db` exposes DB up/down only. Don't hang richer internals off either.
8. **Open redirect via `/oauth/authorize`**: `redirect_uri` must equal a registered URI byte-for-byte; unknown clients or URIs land on our own error page, never on the attacker's URL.
9. **Code interception / replay**: PKCE S256 is enforced when the RP sends a challenge (Grafana does); confidential clients that omit PKCE (Outline) still need the client secret. Codes are hashed at rest and burned on first use *or* first failed attempt.
10. **Cross-tenant app access**: the token endpoint resolves `client_id → tenant_id` through `oauth_client_lookup` (public, no secrets) and sets RLS before reading anything else. A user from tenant B hitting tenant A's app is denied with `wrong_tenant` and audited under A.
11. **Stale access to apps**: a disabled user is rejected at authorize, token and userinfo. Apps that registered a back-channel logout URL receive a logout token when the person is disabled. Apps that did not, including the Grafana demo, keep their own session until it expires.
12. **Signing key compromise**: rotate by inserting a new `signing_keys` row and setting `retired_at` on the old one; the old public key stays in JWKS for 24 h so in-flight tokens still verify, then disappears. Tokens live 1 h.

## Ops habits

- **Migrations** run on container start. `start.sh` first runs `python -m app.preflight`, which reads the database's revision:
  - Already at this version's head: the server starts straight away.
  - Behind: the app is loaded and its startup run once (role check, OAuth setup) before Alembic touches anything, so a version that can't start leaves the database alone.
  - At a revision this version doesn't know: a newer version migrated it and was rolled back. The server starts without migrating.

  Each migration statement has a 2 minute limit, lock waits give up after 30 s, and the whole run gets 3 minutes and one retry, so a stuck migration fails the deploy quickly instead of hanging until Render's 15 minute port check. If loading or starting the app takes over a minute in production, every thread's stack is printed to the log once a minute.
- **Migrations must keep the previous version working**: add tables, columns with defaults and enum values; rename or drop only in a later release. That is what lets the previous version run on a newer database after a rollback.
- **A deploy that fails after migrating**: Render keeps or falls back to the previous version. Versions from 3 November 2026 on start on the newer database. Older ones stop with `Can't locate revision`. For those, set `alembic_version` back to the previous revision; this is only safe when the migration only added things. This happened on 2 and 3 November 2026 with `022_deletion`: three deploys migrated, or found nothing to migrate, and then never opened their port, while the same image started normally in a container limited to the free plan's 0.1 CPU and 512 MB. Until the cause is known, deploy a migration only while you can watch the deploy log.
- **Database**: free Neon Postgres (Render free Postgres expired after 30 days). Set `DATABASE_URL` on both the dashboard and Outline services to Neon's *direct* (non-pooled) connection string; `config.py` translates `sslmode`/`channel_binding` for asyncpg. Neon free keeps point-in-time restore for a short window only, so export with `pg_dump` before risky changes.
- **Cold starts**: Render free sleeps (~30 s wake). Fly with `min_machines_running = 0` wakes faster but still not zero. For a real SLA: keep one machine warm or pay for always-on.
- **Two hosts, one DB (demo)**: Fly can reuse Render's external `DATABASE_URL`. Fine for a portfolio; in production I'd give each environment its own database and secrets.
- **Edge / DNS**: optional Cloudflare in front of the dashboard: Active zone, Full (strict) SSL, rate limits on `/auth/*`, no site-wide bot challenge (see [`docs/cloudflare.md`](cloudflare.md)).
- **IdP apps**: Google + Entra registrations are part of the system. Document who owns them; rotate client secrets like any other credential.
- **Relying parties**: each registered app's secret is shown once; rotate from the Apps menu and paste into the RP. The Grafana demo runs on Render's free tier with SQLite, so its user table is ephemeral. That is fine because users are re-created from our claims on every sign-in.
- **Expired auth codes**: purged opportunistically per tenant on each successful authorize (rows older than 10 min past expiry). A cron would be cleaner at scale.

## Database roles

Row-level security only works if the app's database role can't skip it. Superusers and roles with `BYPASSRLS` ignore every policy, and Neon's default `neondb_owner` has `BYPASSRLS`. So the dashboard uses two connections:

- `DATABASE_URL`: the `tenant_app` role, `NOSUPERUSER NOBYPASSRLS`, with only data privileges. The app checks this at startup and refuses to start in production otherwise.
- `MIGRATION_DATABASE_URL`: the owner (`neondb_owner`), used only by `alembic upgrade head` in `start.sh` and by Outline's bootstrap endpoint.

Creating the role (run as the owner; generate the password, never commit it):

```sql
CREATE ROLE tenant_app LOGIN PASSWORD '<generated>' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
GRANT CONNECT ON DATABASE neondb TO tenant_app;
GRANT USAGE ON SCHEMA public TO tenant_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO tenant_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO tenant_app;
-- Tables and sequences created by future migrations
ALTER DEFAULT PRIVILEGES FOR ROLE neondb_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO tenant_app;
ALTER DEFAULT PRIVILEGES FOR ROLE neondb_owner IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO tenant_app;
```

Create it with SQL and check `SELECT rolbypassrls FROM pg_roles WHERE rolname = 'tenant_app'` is false afterwards. Neon's own owner role has `BYPASSRLS`, so don't assume roles made in the Neon console are restricted.

## Webhook sender

Queued webhooks are sent by a task inside the web process, every 5 seconds. Set `WEBHOOKS_WORKER_ENABLED=false` on every instance but one if the service ever scales out (rows are claimed with `FOR UPDATE SKIP LOCKED`, so two senders don't double-send, but one is enough). On Render's free tier the instance sleeps after 15 minutes without traffic; queued retries wait until it wakes. Deliveries older than 30 days are pruned when new ones are queued.

Account provisioning (Slack, Zoom) works the same way: changes are queued in `provision_outbox` and a task in the web process works through them every 5 seconds, retrying for about 7 hours when the app is busy or down. `PROVISIONING_WORKER_ENABLED=false` turns it off on extra instances. The Slack token and Zoom keys are stored encrypted with `DATA_ENCRYPTION_KEY`. Migration `024_provisioning` adds the tables.

## Infra path

Live Render demo: **Blueprint** (`render.yaml`). Optional state-managed twin: **`infra/render`** (Terraform). Fly: **`fly.toml` + flyctl** (see `/infra/README.md` for why not Terraform-on-Fly yet).

## Ask (built-in model)

Ask works for every company with no setup. Questions go to Cloudflare Workers AI
(`ASK_BUILTIN_MODEL`, default `@cf/google/gemma-4-26b-a4b-it`) with the Tenant
Access account's token, set as `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_AI_TOKEN`.
The token only needs the **Workers AI: Read** and **Workers AI: Edit** permissions.

- Each plan has a daily cap (Free 20, Team 100, Business 300 questions, UTC days),
  counted in `tenants.ask_usage_count`. Failed calls don't count.
- On Cloudflare's Workers Free plan, usage stops at 10,000 Neurons a day (roughly
  250 questions) and Ask answers "busy" until 00:00 UTC. Nothing is billed. The
  Workers Paid plan (5 USD/month) lifts that and bills about 0.0004 USD per question.
- A company's own Gemini key skips the cap and goes to Google instead. Google's
  terms require a paid key for users in the EEA.
- The owner can turn Ask off for the company (`PUT /ask/enabled`).
- To switch model, change `ASK_BUILTIN_MODEL`. Any Workers AI chat model works.
