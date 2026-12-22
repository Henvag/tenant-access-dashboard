# Tenant Access Dashboard

I wanted a small, finished project that shows how I think about multi-tenant SaaS: identity, isolation, and shipping it as one portable image.

**Idea:** a company registers. People sign in with Google or Microsoft. An admin can see who has access, and cannot see another company's people, even if the app code forgets a filter. The dashboard is also an **OpenID Connect provider** and a **SAML identity provider**: register Grafana (or any OIDC app) or a cloud app like Slack (SAML) under **Apps**, decide who may use it, and your team signs in to it with the same account. For Slack it can also create and deactivate people's accounts (SCIM). Every sign-in and denial lands in the audit log, which is sealed as a hash chain so later edits show up ([docs/audit-chain.md](docs/audit-chain.md)).

**Who makes it:** Tenant Access ([tenantaccess.me](https://tenantaccess.me)) is sign-in and access control for self-hosted tools, made by [Teknologihjelpen](https://teknologihjelpen.no) in Bergen, Norway. It has no connection to other products named Tenant Access. How it compares with Cloudflare Access, Entra ID Free, authentik and Keycloak is on [tenantaccess.me/compare](https://tenantaccess.me/compare).

**Who it is for:** small Norwegian companies (5 to 50 people) that run their own tools, such as Grafana, Outline and Gitea, and the IT consultancies that look after them. Prices are per company in NOK, and the UI is in English and Norwegian. What is stored and where it is hosted is on the [privacy page](https://tenantaccess.me/privacy).

[![CI](https://github.com/Henvag/tenant-access-dashboard/actions/workflows/ci.yml/badge.svg)](https://github.com/Henvag/tenant-access-dashboard/actions/workflows/ci.yml)

**Use it from Claude:** Tenant Access is in [Claude's connector directory](https://claude.ai/directory/connectors/tenant-access). It is a remote MCP server at `https://tenantaccess.me/mcp`: an admin adds it in Claude (or ChatGPT, Codex or another MCP client), signs in with OAuth, and asks about people, apps and the audit log, or asks to deactivate someone who left (an admin approves it in the dashboard). See [Connect an AI assistant (MCP)](#connect-an-ai-assistant-mcp).

**Try it in a minute:** open https://tenantaccess.me and watch the 25-second product film, or press **Explore the live demo** to land in a sample company (Nordlys Analytics) as its owner. No account needed, and the demo is read-only.

| | URL | Role |
| --- | --- | --- |
| **Dashboard** | https://tenantaccess.me | Cloudflare → Render, database on Neon. Free tier cold start can take ~30 s. Fallback: https://tenant-access-dashboard-eu.onrender.com |
| **Grafana** | https://tenant-access-grafana.onrender.com | Demo app that signs in *through* the dashboard (SSO + role mapping) |
| **Outline** | https://tenant-access-outline.onrender.com | Notion-like wiki, same OIDC provider (second relying party) |

---

## Screenshots

Screenshots are from the read-only demo company.

| Landing | Overview |
| --- | --- |
| ![Landing](docs/screenshots/landing.png) | ![Overview](docs/screenshots/overview.png) |

| People | Apps |
| --- | --- |
| ![People](docs/screenshots/people.png) | ![Apps](docs/screenshots/apps.png) |

| Audit | Grafana (after SSO) |
| --- | --- |
| ![Audit](docs/screenshots/audit.png) | ![Grafana](docs/screenshots/grafana.png) |

| Outline (after SSO) | Sign-in (NO) |
| --- | --- |
| ![Outline](docs/screenshots/outline.png) | ![Norwegian](docs/screenshots/norwegian.png) |

| Billing (Team) |
| --- |
| ![Billing](docs/screenshots/billing.png) |

## Try it

**Without an account:** press **Explore the live demo** on the landing page. You're signed in as Ingrid, owner of Nordlys Analytics, with nine people, three apps and a week of audit history. Everything is visible and nothing can be changed.

**With your own company:**

1. Open the dashboard, choose **Register company**, name it, and sign in with **Google** or **Microsoft**. The company is created for your verified email domain and you become its owner. A Gmail or Outlook address gets a private workspace instead, since nobody owns those domains.
2. Colleagues on the same domain just sign in and join as members.
3. **Overview** is stats and recent activity. **People** is the directory: the company **owner** (first signer) can promote, demote, and disable access; promoted admins can disable members. **Audit** lists sign-ins, failures, and access changes.
4. **Apps** (admin): register an OIDC or SAML app, pick who can use it (everyone / admins / assigned), and copy the client id and secret (OIDC) or the sign-in URL and certificate (SAML). For Slack, paste a SCIM token too, so accounts are created when you grant access and deactivated when you switch someone off. Zoom works the same way for accounts only, with the keys of a Zoom Server-to-Server OAuth app. Everyone gets a **Your apps** launcher on Overview.
5. Open Grafana or Outline and choose **Sign in with Tenant Access**. Grafana maps roles (Admin / Editor / Viewer). Outline is the wiki. Try a user who is not assigned; the denial shows up in **Audit**.
6. Register a second company with an account on another domain and sign in there. You should only see that tenant, including its apps.
7. **Billing** (owner): Free, Team, and Business, with seat and app limits. Card checkout goes through Stripe.

8. **Ask** (everyone): questions about your own workspace ("who hasn't signed in this week?"), answered by a built-in model (Gemma 4 on Cloudflare Workers AI) with no setup and a daily question limit per plan. A company can add its own paid Gemini key instead. **AI tools** (admin): connect Claude Code, Codex or another MCP client to the workspace with a scoped token. See [docs/mcp.md](docs/mcp.md).

There is an **EN / NO** language toggle if you want to check the UI.

---

## Why RLS, not just `WHERE tenant_id = ?`

The classic multi-tenant bug is forgetting the tenant filter somewhere. I put isolation in Postgres so the database refuses to leak rows:

```sql
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
ALTER TABLE users FORCE ROW LEVEL SECURITY;   -- even the table owner

CREATE POLICY users_tenant_isolation ON users
  USING      (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
  WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);
```

On every request that needs tenant data I set the context for that transaction:

```python
await session.execute(
    text("SELECT set_config('app.tenant_id', :tenant_id, true)"),
    {"tenant_id": str(tenant_id)},
)
```

No context -> empty reads and rejected writes. CI runs the RLS tests as a normal DB role, not a superuser (superusers bypass RLS and would fake the result).

The same goes for production. Superusers and roles with `BYPASSRLS` skip every policy, and Neon's default `neondb_owner` has `BYPASSRLS`. So the app runs as a restricted `tenant_app` role (`DATABASE_URL`), migrations run as the owner (`MIGRATION_DATABASE_URL`), and the app refuses to start in production if its role can bypass RLS. Queries also filter on `tenant_id` explicitly, so a misconfigured role doesn't turn into a leak on its own.

## A public demo that can't leak or be vandalised

Letting anonymous visitors sit in an admin seat is only fine if the seat can't do anything, so the demo is locked down on the server, not just in the UI:

- `POST /auth/demo` signs the visitor in as the owner of a fixed company on the reserved `nordlys.example` domain. No Google or Microsoft account can ever resolve to it.
- An app-wide FastAPI dependency answers every non-GET request from a demo session with `403 demo_read_only`. Billing checkout, invites, app registration, role changes and AI keys are all covered by that one rule.
- The demo's apps point at `nordlys.example` redirect URIs, have no launch URL, and their client secrets were thrown away at seed time, so no relying party can complete a sign-in through them. There are no Ask or agent keys.
- Visitors' IP addresses and user agents are never written to the shared audit log, and OIDC role claims for the demo are capped at `member`.
- The demo refuses to start if the database role is a superuser or has `BYPASSRLS`, because the admin views rely on RLS to stay inside one company.
- Each demo sign-in moves the seeded timestamps forward so the activity always looks recent, and prunes anything older than a day.

Code: [`backend/app/demo.py`](backend/app/demo.py), tests in [`backend/tests/test_demo.py`](backend/tests/test_demo.py). The landing-page film is made from that company with [HyperFrames](https://github.com/heygen-com/hyperframes); its source and capture script are in [`film/`](film/). [`scripts/capture-demo.mjs`](scripts/capture-demo.mjs) retakes the README screenshots.

## Sign-in -> tenant

```
Google or Entra (OIDC) ──id_token──▶ FastAPI ──▶ email domain ──▶ tenant
```

Roughly:

1. User picks Google or Microsoft. Authlib handles the OIDC flow; both IdPs land on the same `/auth/callback`.
2. Only a **verified** email counts. Google must say `email_verified`. With Entra's multi-tenant `common` endpoint anyone can create a directory and give a user any address, so a work account's email is trusted only when the token carries `xms_edov: true` (the directory verified that domain); personal Microsoft accounts are verified by Microsoft. This closes the "nOAuth" takeover.
3. The verified email domain (or Google Workspace `hd`) has to match a tenant. There is no unauthenticated "create tenant" call: **Register company** is this same sign-in carrying a company name, and the tenant is created for the domain the IdP just verified, so nobody can claim a domain they can't sign in with. Gmail/Outlook-style addresses are keyed by the full address, one private workspace each.
4. User is created/updated **inside** that tenant's RLS context, stored with `idp` + `oidc_sub`. First user gets admin. An existing account is never linked to a new provider or subject by email alone; that sign-in is refused as `identity_conflict`. I write audit events for success and for failed sign-ins when we know the tenant.
5. Session cookie holds `user_id` + `tenant_id`; later requests re-apply RLS from that.

Roles are deliberately just `admin` and `user` (plus the tenant **owner**, the first admin). I kept the surface small on purpose.

## Being the identity provider

Consuming OIDC from Google is table stakes; the interesting half of an identity product is *issuing* identity to other apps. So the dashboard also speaks OIDC outward:

```
Grafana ──/oauth/authorize──▶ dashboard  (session? tenant? disabled? policy?)
        ◀─────code────────────           audit: app_login / app_login_denied
Grafana ──/oauth/token (secret + PKCE)──▶ RS256 id_token + access_token
Grafana ──/oauth/userinfo─────────────▶ email, name, role, tenant
```

- **Discovery + JWKS** at `/.well-known/openid-configuration` and `/.well-known/jwks.json`. Signing keys are RSA-2048, stored in Postgres (both hosts have ephemeral disks), cached in memory, rotatable.
- **Authorization code + PKCE (S256) only.** Codes are hashed at rest, single-use, live 60 s, and are burned on any failed exchange. Client secrets are stored hashed.
- **Redirect URIs must match exactly.** An unregistered URI never gets a redirect. The user sees a dashboard error page instead.
- **Access policy per app:** everyone, admins only, or an explicit list of people. Denials say why (`not_assigned`, `admins_only`, `user_disabled`, `wrong_tenant`, `app_disabled`).
- **Role claim** is `owner` / `admin` / `member`, so relying parties can map it. Grafana turns that into Admin / Editor / Viewer via `GF_AUTH_GENERIC_OAUTH_ROLE_ATTRIBUTE_PATH`.
- **RLS still applies.** Clients, grants and codes are tenant tables under FORCE RLS. The unauthenticated token endpoint resolves `client_id -> tenant_id` through a tiny secret-free lookup table, sets the tenant, and only then reads the protected rows.
- **Not signed in yet?** The authorize request is parked in the session; after Google/Microsoft sign-in the callback resumes it, so "Sign in to continue to Grafana" is a real flow, not a dead end.

### SAML for cloud apps

Cloud apps like Slack and Zoom only take SAML 2.0 for single sign-on, so an app can be registered as SAML instead of OpenID Connect. The admin gives the app's entity ID and ACS URL (the Slack template only needs the workspace URL) and pastes our sign-in URL, issuer and certificate into the app.

```
Slack ──AuthnRequest (POST or redirect)──▶ /saml/{client_id}/sso   (same checks as OIDC)
      ◀──auto-posted signed Response──────                        audit: app_login, protocol saml
```

- **Same access rules as OIDC:** access policy, grants, disabled people and company boundaries, audited the same way.
- **Only the registered ACS URL** ever receives a response. A request that names another ACS URL or entity ID is refused.
- **Response and assertion are both signed** (RSA-SHA256, exclusive C14N) with a self-signed certificate stored in Postgres. It is separate from the OIDC keys, because admins paste it into each app and it should not rotate with them.
- **POST binding works with Lax cookies:** the app's cross-site form post is turned into a top-level redirect to ourselves, so the session cookie comes along and the request can be parked while someone signs in.
- **Dashboard tiles** start an IdP-initiated sign-in at `/saml/{client_id}/launch` when the app has no start page of its own.
- **Tested against real apps:** BookStack, Keycloak and GitLab on a test machine, and a public SAML test site. CI uses a SAML service-provider library (python3-saml on xmlsec). Not yet tried against a paid Slack workspace.

Together with SCIM-style account provisioning for Slack, that covers both halves for cloud apps: who can sign in, and whose account exists.

## Connect an AI assistant (MCP)

The dashboard serves a remote [Model Context Protocol](https://modelcontextprotocol.io) server at `POST /mcp` (Streamable HTTP, stateless JSON-RPC, written by hand without an SDK).

| Tool | Access | What it does |
| --- | --- | --- |
| `list_people` | read | People in the company, their role, status and last sign-in |
| `get_person` | read | One person: their apps and why, accounts in connected apps, open requests, latest events |
| `list_apps` | read | Connected apps and who may open each one |
| `access_review` | read | Admins, inactive people with access, deactivated people with accounts left open, AI tools |
| `read_audit_log` | read | Recent audit events, filtered by time or type |
| `check_audit_chain` | read | Checks that no audit event was changed or removed |
| `offboarding_status` | read | What happened in each app when a person was deactivated, and what to check by hand |
| `list_my_requests` | read | The admin's AI requests and whether each is waiting, approved, rejected or expired |
| `deactivate_user` | write | Asks to deactivate a person everywhere; runs when an admin approves it under AI tools |
| `reactivate_user` | write, opt-in | Asks to switch a deactivated person back on; always waits for approval |
| `grant_app_access` | write, opt-in | Asks to give a person access to one app; always waits for approval |
| `remove_app_access` | write, opt-in | Asks to remove a person's access to one app; always waits for approval |

Opt-in tools are off until an admin ticks them for a token under **AI tools**.

- **Sign-in:** OAuth (authorization code with PKCE) and dynamic client registration (RFC 7591), discovered via RFC 9728 and RFC 8414 metadata. Only admins can approve the consent page, and they pick read-only or read and write. Access tokens last an hour, refresh tokens rotate.
- **Tokens instead:** admins can also make a scoped token under **AI tools** for clients without OAuth, such as Claude Code or Codex in a terminal.
- **Isolation:** every token carries its company, so the same row-level security applies as in the dashboard. A tool call can never reach another company.
- **Audit:** connecting, revoking and every tool call land in the audit log.
- **Prompts:** `offboard_person`, `access_review` and `security_check` show up as ready-made tasks (slash commands in Claude). They only use the tools above.

Setup for Claude, Claude Code and Codex: [docs/mcp.md](docs/mcp.md).

## Domains, webhooks and export

Three things an IT team expects once more than one person relies on the dashboard:

- **More than one domain.** The first domain is proved by the owner's sign-in. Under **Organization**, the owner can add another (say `acme.com` next to `acme.no`) and publish a TXT record at `_tenant-access.<domain>`. **Check DNS** looks it up over DNS-over-HTTPS; once it matches, people with verified addresses on that domain join this company. A domain can be verified by one company only (a partial unique index enforces it), and shared mailbox domains like `gmail.com` are refused.
- **Company accounts only.** An optional rule refuses personal Google accounts that use the company address (they carry no `hd` claim) and personal Microsoft accounts, so only Google Workspace and Entra work accounts get in. Refusals show in **Audit** as `managed_account_required`.
- **Webhooks.** Admins add up to three HTTPS endpoints and pick which audit events to receive. Each audit row queues its deliveries in the same transaction (an outbox), and a background task sends them signed with [Standard Webhooks](https://www.standardwebhooks.com) headers, so any Standard Webhooks library can verify them. Failed sends retry with backoff for about seven hours. Private, loopback and link-local addresses are refused before every send, redirects are not followed, and the signing secret is shown once and stored encrypted. The delivery queue table holds only ids and due times, so the sender finds work without reading across tenants, then reads each delivery under that tenant's RLS context.
- **CSV export.** **Download CSV** on the audit log exports everything your plan keeps. Cells that would run as spreadsheet formulas are escaped, and the export itself is audited.

## Outside admins (partner mode)

Small companies often have an IT firm look after their tools. Under **People**, the owner can invite up to three **outside admins** by exact email address, say `kari@itfirma.no` for a company on `fjordbakeriet.no`:

- Kari signs in with Google or Microsoft as usual. If the verified address matches an open invite, she gets an admin account row inside that company, marked **External**. If her own domain has no company, she lands in the one that invited her.
- One sign-in identity can now hold an account row in several companies, so `users.email` and `(idp, oidc_sub)` are unique per company. A secret-free lookup table maps the identity to the companies it is in. That table only answers "which companies may this identity enter"; every read of company data still runs as one row under one company's RLS scope.
- A **company switcher** in the sidebar writes a new session for the other row after re-checking the lookup, and the switch is audited in the company being entered.
- Outside admins don't use the company's seats and are always admins, never owner, so the client can switch them off like anyone else. An invite never attaches a second identity to an address the company already has (the same rule that blocks nOAuth).

## Deleting people and companies

Only the owner deletes, and it can't be undone:

- **A person** (People, row menu). Their account row goes, and the database cascades their app grants, sign-in codes and company membership. Apps with back-channel logout are told at once, as when someone is switched off. Audit events about them stay, so the company can still see what happened, but their email, IP address and browser are blanked in those rows, in other events' details and in the 30-day webhook delivery log. The dashboard shows them as "Deleted person".
- **The whole company** (Organization, typed confirmation of the domain). Card billing is cancelled at Stripe first; if that fails, nothing is deleted. Then the tenant row goes and every table cascades, outside admins' memberships included. Stripe keeps its own payment records for accounting.

Two things around that: under Organization the owner can first **download the company's data**, a ZIP with a CSV file per kind of data and no secrets. And **audit events are deleted automatically after 12 months**. The audit log is a hash chain, so each scheduled deletion leaves an event with the last deleted number and hash, and the tamper check carries on from there ([docs/audit-chain.md](docs/audit-chain.md)).

## What I used

| | | Why I picked it |
| --- | --- | --- |
| API | FastAPI, SQLAlchemy 2 async, Alembic | Comfortable, typed, good async Postgres story |
| Auth | Authlib (Google + Entra ID) | One OIDC path for two IdPs |
| OIDC provider | joserfc (RS256 JWT/JWKS), PKCE | Issue tokens to apps like Grafana; keys live in Postgres |
| DB | PostgreSQL 16 + RLS on Neon (free tier) | Isolation where I can't forget it; Neon because Render's free Postgres expires after 30 days |
| UI | React + TypeScript + Vite | Built into the API image. One origin, one cookie |
| AI | Cloudflare Workers AI or the company's own Gemini key (Ask); an MCP server at `/mcp` for AI tools | The built-in Ask key is a server setting; company keys are stored encrypted, AI tool tokens only as a SHA-256 hash |
| Ship | Docker, GitHub Actions, Render, Cloudflare | One portable image; Cloudflare in front for the custom domain |
| Ops | JSON logs, request IDs, `/health`, basic security headers | Something useful when the free tier misbehaves |

One container builds the frontend, copies it in, runs migrations on start, and serves everything.

## Layout

```
backend/
  app/
    api/         auth, tenants, users, audit, apps, oauth (provider)
    auth/        identity, oidc, rls, audit
    oauth/       signing keys, PKCE, codes, access policy
    models/      Tenant, User, AuditEvent, OAuthClient, AppGrant, OAuthCode, SigningKey
    demo.py      read-only sample company behind "Explore the live demo"
    config.py    public URL from RENDER_EXTERNAL_URL or PUBLIC_BASE_URL
  alembic/
  tests/
frontend/        EN/NO i18n, dashboard, landing + product film
film/            HyperFrames source of the landing-page film
Dockerfile · docker-compose.yml · render.yaml · fly.toml
infra/render/  Terraform twin of the Render Blueprint (optional)
docs/handbook/ Handbook: architecture, runbooks, decisions, services
docs/ops.md    How I'd run this + threat notes
docs/cloudflare.md  Optional Cloudflare DNS/proxy + auth rate limits
docs/billing.md     Stripe + Vipps plans (Free / Team / Business)
.github/workflows/ci.yml
```

---

## Run it yourself

**Docker** (easiest):

```powershell
docker compose up --build
```

Then http://localhost:8000. Postgres is on host port **5433**.  
Redirect URI for both IdPs: `http://localhost:8000/auth/callback`.

**Without Docker:** Postgres 16, Python 3.12, Node 22.

```powershell
cd backend
copy .env.example .env
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt -r requirements-dev.txt
.\.venv\Scripts\alembic upgrade head
.\.venv\Scripts\uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

```powershell
cd frontend
npm install
npm run dev
```

### Google

Create a Web OAuth client. Origins: `http://localhost:5173`, `http://localhost:8000` (plus the production URLs below). Redirect: `http://localhost:8000/auth/callback`. Add yourself as a test user on the consent screen.

### Microsoft Entra

I used a free personal Microsoft account. No paid Azure subscription for app registration.

1. [Entra admin center](https://entra.microsoft.com) -> App registrations -> New
2. Accounts: any org directory **and** personal Microsoft accounts
3. Redirect (Web): `http://localhost:8000/auth/callback`
4. Client secret -> `ENTRA_CLIENT_ID` / `ENTRA_CLIENT_SECRET`. Leave `ENTRA_TENANT_ID=common`
5. Token configuration -> Add optional claim -> ID: add `email` and `xms_edov`. Work accounts are refused without `xms_edov: true`, because an unverified Entra email can be set to anyone's address. Personal accounts work either way.

`outlook.com` / `hotmail.com` / `live.com` all normalize to `outlook.com`, and each address on them gets its own private workspace.

## Tests & CI

```powershell
cd backend
$env:TEST_DATABASE_URL = "postgresql+asyncpg://postgres:postgres@localhost:5432/access_dashboard_test"
.\.venv\Scripts\pytest
```

I care most that tenant A cannot see B's users, audit rows or apps, and that no tenant context fails closed. The provider tests run the whole code flow over HTTP: register app -> denied -> grant -> code -> token (Basic auth + PKCE) -> userinfo -> replayed code rejected -> audit rows present.

Every push runs pytest, a frontend production build, and a Docker build. Render redeploys `main` from the blueprint.

---

## Deploy

### Render

1. Push the repo -> New Blueprint -> pick `render.yaml`
2. Paste Google / Entra client credentials. Session secret is generated for you.
3. Add redirects:
   - `https://tenant-access-dashboard.onrender.com/auth/callback`
   - Google origin: `https://tenant-access-dashboard.onrender.com`

4. Set `DATABASE_URL` on the dashboard and Outline services (it's `sync: false` in the blueprint). I use a free [Neon](https://neon.tech) project in the same region (`eu-central-1`, next to Render's Frankfurt). Use Neon's **direct** connection string, not the pooled one: asyncpg's prepared statements don't survive PgBouncer.
   On the dashboard, `DATABASE_URL` must be a restricted role and the owner goes in `MIGRATION_DATABASE_URL` (see [docs/ops.md](docs/ops.md#database-roles)); otherwise the service won't start.

Fair warning on free: the web service sleeps after 15 minutes idle, so the first request takes ~30 s.

### Grafana as a relying party

`render.yaml` also declares `tenant-access-grafana`: stock `grafana/grafana-oss` with generic OAuth pointed at the dashboard and the login form disabled, so SSO is the only way in.

1. In the dashboard -> **Apps -> New app** -> choose **Grafana** from the catalog.
2. Paste your Grafana base URL (e.g. `https://tenant-access-grafana.onrender.com`). Redirect and launch paths are filled in for you.
3. Copy the client id / secret into the Grafana service's `GF_AUTH_GENERIC_OAUTH_CLIENT_ID` / `GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET` env vars and redeploy.
4. Open Grafana -> **Sign in with Tenant Access**. Role mapping is in the blueprint: `owner` -> Admin, `admin` -> Editor, `member` -> Viewer.

### Outline as a relying party

Outline is a self-hosted Notion-like wiki (image pinned in `Dockerfile.outline`). It needs **Postgres + Redis** (also in the blueprint), so it's heavier than Grafana on the free tier. Fine for a demo; don't treat Outline's local file storage as durable (ephemeral disk).

1. **Apps -> New app** -> choose **Outline** from the catalog.
2. Paste your Outline base URL (e.g. `https://tenant-access-outline.onrender.com`). Redirect (`/auth/oidc.callback`) and launch URL are derived automatically.
3. Paste client id / secret into Outline's `OIDC_CLIENT_ID` / `OIDC_CLIENT_SECRET` and redeploy.
4. Open Outline -> **Continue with Tenant Access**.

Any other OpenID Connect app: pick **Custom OpenID Connect** and enter redirect URIs yourself.

Tokens include `preferred_username` (email) so Outline's default username claim works; we also set `OIDC_USERNAME_CLAIM=email` in the blueprint.

**Members:** Outline creates a person from whoever is signed into the dashboard when OIDC finishes. To add a second email, sign out of both Outline and the dashboard, sign into the dashboard as that email, then launch Outline again. One Outline install is one shared workspace.

Bookmarkable admin views: `?view=apps`, `?view=people`, `?view=audit` on the dashboard URL.

Locally, any OIDC client works against `http://localhost:8000` (issuer, discovery, JWKS).

### Fly.io (paused)

The same image also ran on Fly.io to show it isn't tied to one host. That deployment is paused for now; `fly.toml` stays in the repo, and `PUBLIC_BASE_URL` is what any non-Render host needs to set.

### Infra as code

- **Live Render demo:** Blueprint (`render.yaml`).
- **Optional Terraform:** `infra/render/`. Same web + Postgres shape if you prefer state over Blueprint. See [`infra/README.md`](infra/README.md).
- **Fly (paused):** `fly.toml` + `flyctl`.

### Ops & threat model

Start with the [handbook](docs/handbook/README.md): architecture, deploy and rollback, runbooks for common failures, the security model, a dated decision log and the list of outside services. How I think about sessions, RLS, secrets, cold starts, and what's still missing: [`docs/ops.md`](docs/ops.md). Optional Cloudflare edge (custom domain, SSL, rate limits without a global bot wall): [`docs/cloudflare.md`](docs/cloudflare.md). Monetization (Stripe card subscriptions + Vipps annual): [`docs/billing.md`](docs/billing.md).

---

## What I left out

I capped the scope so I could actually finish it. No fancy role hierarchy, no on-prem AD, no login rate limiting yet.

The OIDC provider is intentionally a subset: authorization code + PKCE with confidential clients, RS256, no refresh tokens, no dynamic client registration, no consent screen (the admin's access policy *is* the consent). Enough for real apps like Grafana; not a drop-in Keycloak.

What I *did* want in the repo: RLS isolation, Google + Entra, an audit trail (including failures, access/role changes and app sign-ins), owner vs promoted admin, disable/re-enable, **an OIDC provider with per-app access policies and live Grafana + Outline wired to it**, a **read-only public demo** with a short product film, basic observability, EN/NO UI, **one portable image**, a short ops write-up, and Terraform as an optional path next to the Blueprint.
