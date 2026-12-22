# 4. Runbooks

What to do when something breaks. Each one: what you see, what to check, what to do.
When you fix something new, add a runbook here.

## Site is slow or shows "Application loading"

**You see:** the first page after a quiet period takes 30 to 60 seconds, or Render's
"Application loading" page.

**Why:** the dashboard is on Render's free plan, which sleeps after 15 minutes without
traffic. The edge Worker serves the public pages at once and wakes Render in the
background, but sign-in, the dashboard, `/oauth/*` and `/mcp` wait for Render.

**Do:** nothing, wait a minute. This is expected on the free plan. The fix is a paid
Render instance (Starter, about 7 USD/month). When that happens, remove the edge
Worker routes in Cloudflare (see [cloudflare/edge/README.md](../../cloudflare/edge/README.md#turning-it-off)).

Do not set up a pinger to keep it awake: the free hours (750 a month) are shared with
the other free services in the Render workspace, and a 24/7 pinger would use them up.

## Cloudflare email: Workers KV daily limit reached (50% / 100%)

**You see:** an email "[Alert] KV daily operation limit 50% reached". Free plan: 1,000
writes and 100,000 reads a day, reset at 00:00 UTC (01:00 Norwegian time).

**Why:** only the edge Worker uses KV. Writes should be rare (a page is stored only
when it changed), so many writes mean something makes the pages differ on every fetch.
On 2026-11-30 that was Cloudflare Email Obfuscation rewriting a mailto link with a
random code; the Worker now ignores that. A new per-response value in the HTML (a
nonce, a timestamp, another Cloudflare rewrite) would cause the same thing.

**Check:** fetch a page twice straight from Render and compare:
`curl -s 'https://tenantaccess.me/?a=1' > a; curl -s 'https://tenantaccess.me/?a=2' > b; diff a b`
(the query string skips the Worker). Ignore the `a=1`/`a=2` lines.

**Do:** nothing urgent. If the limit is reached, the Worker passes visits to Render and
the site still works, only slower while Render wakes. Fix whatever changes per response
(or make `digest()` in `cloudflare/edge/worker.js` ignore it). Don't upgrade to Workers
Paid for this.

## Site is down for everyone

**Check in this order:**

1. `https://tenant-access-dashboard-eu.onrender.com/health/db`. If this works but
   tenantaccess.me does not, the problem is Cloudflare (DNS, SSL mode, a rule). See
   [cloudflare.md](../cloudflare.md).
2. Render dashboard, `tenant-access-dashboard`, **Events** and **Logs**. Was there a
   failed deploy? Is the service suspended (out of free hours)?
3. Neon console, project `tenant-access`. Is the compute running? Over the free limits?
4. Render and Neon status pages for an outage on their side.

**Out of free hours:** Render suspends free services until the next month. Options: wait,
pay for the dashboard service, or suspend other free services in the workspace.

## Database problems

**"Can't connect" / health check fails:**

- Neon suspends idle computes; the first connection wakes it in a few seconds. That is
  normal.
- `DATABASE_URL` must be Neon's **direct** URL, not the pooled one (`-pooler` in the
  host). asyncpg breaks behind PgBouncer.
- Neon's free plan has a monthly compute and storage limit. Check usage in the Neon
  console. See the next section if Neon emails about it.

## Neon email: compute allowance used (80% / 100%)

The free plan gives 100 CU-hours a month. The compute is 0.25 CU, so it can be awake about
400 hours, a bit over half the month. It only stays inside that if it scales to zero
(after 5 minutes without queries, `suspend_timeout_seconds` 0 means that default).

**What happened in November 2026:** Render's health check called `/health` every 5
seconds, and `/health` ran `SELECT 1`. The webhook and Slack workers also queried their
outboxes every 5 seconds. So the database was awake whenever Render was, and Render is
awake most of the day because the edge Worker wakes it on visits. Fixed in December 2026:
`/health` no longer touches the database, and the workers wait for a doorbell instead of
polling (see [Background work](02-architecture.md#background-work)).

**If it happens again:**

1. Neon console, project `tenant-access`, **Monitoring**: is the compute ever suspended?
   If it never goes idle, something queries the database on a timer.
2. Render logs for `tenant-access-dashboard`: look for a path called every few seconds or
   minutes that uses the database. Visitors' public pages (served by the edge Worker),
   `/health` and `/billing/plans` do not.
3. Outline uses the same Neon compute (database `outline`). Its `/_health` checks the
   database, so while Outline is awake Neon is too. It sleeps after 15 minutes like the
   dashboard; leave it asleep when it is not being shown.
4. Do not upgrade the plan or add a keep-alive. Neon's compute starts again in under a
   second on the next query.

**App refuses to start with an RLS / BYPASSRLS message:** `DATABASE_URL` points at a role
that can skip row-level security, usually `neondb_owner`. Point it back at `tenant_app`.
Never "fix" this by turning the check off. See [ops.md, Database roles](../ops.md#database-roles).

**"permission denied" for a table:** a new table was made by a role other than
`neondb_owner`, so the default grants did not apply. Grant `tenant_app` the same rights
as in ops.md.

**History:** on 2026-10-31 Render's free Postgres expired after 30 days and the site went
down. The database moved to Neon (free). Old data was not moved.

## Deploy migrated, then the app will not start

**You see:** a deploy runs migrations, then never opens its port, and Render falls back to
the previous version, which then stops with `Can't locate revision`.

**Why:** this happened on 2026-11-02 and 2026-11-03 with `022_deletion`. The cause was
never found. Since then `preflight.py` makes it much less likely, and versions from
2026-11-03 on start on a newer database.

**Do:**

1. Read the deploy log. Preflight and `start.sh` log each step, and if start-up takes over
   a minute a stack dump of every thread is printed once a minute. That shows where it hangs.
2. If an older version must run on the newer database, and the newer migration **only added
   things**, set the version back as the owner:
   `UPDATE alembic_version SET version_num = '<previous revision id>';`
3. Redeploy the fixed version and watch it.

## Outline will not deploy or sign in

Outline is the heaviest free service (Node, Redis, its own `outline` database on Neon).

- **Out of memory:** keep `WEB_CONCURRENCY=1` and `NODE_OPTIONS=--max-old-space-size=384`
  (in `render.yaml`).
- **"permission denied for schema public":** Outline needs owner rights on its database.
  `outline-entrypoint.sh` switches `DATABASE_URL` to the `outline` database. Check
  Outline's `DATABASE_URL` in Render, then redeploy Outline after the dashboard is live.
- **Sign-in loops back to the dashboard:** Outline's `OIDC_AUTH_URI` must be on
  `https://tenantaccess.me` (the domain people sign in on), while token and userinfo go to
  the `onrender.com` address. Same for Grafana. These are set in `render.yaml`.
- **"invalid client":** the client id/secret in Render does not match the app under
  **Apps**. Rotate the secret in the dashboard and paste it into Render.
- Outline's file storage is local and is lost on every deploy. Fine for a demo.

## Grafana sign-in fails

- Same auth URL rule as Outline above.
- Grafana keeps its own session after someone is switched off, unless a sign-out connector
  is set up for it (Apps, Grafana, sign-out).
- Grafana's users live in SQLite on an ephemeral disk. They are recreated on each sign-in.

## People cannot sign in

- **Microsoft work account refused:** the Entra app registration must send the `xms_edov`
  optional claim. Without it work accounts are refused on purpose (nOAuth protection).
- **`identity_conflict` in Audit:** the same email signed in with another provider or
  account. This is refused on purpose. The person must use the provider they first used,
  or the owner deletes and re-adds them.
- **`managed_account_required`:** the company turned on "company accounts only".
- **`user_disabled`:** they were switched off. Enable them again under People.
- **Google or Microsoft error page before reaching us:** check that the redirect URI
  `https://tenantaccess.me/auth/callback` is registered in Google Cloud and Entra.

## Ask says "busy"

Workers AI's free plan stops at 10,000 Neurons a day (about 250 questions). It resets at
00:00 UTC (01:00 Norwegian time in winter). Nothing is billed. For more, move the
Cloudflare account to Workers Paid (5 USD/month). Also check `CLOUDFLARE_AI_TOKEN` has not
expired.

## Webhooks, Slack or Zoom changes are not arriving

- The sender only runs while Render is awake. Queued work goes out after it wakes and
  retries for about 7 hours. New work is picked up at once (doorbell), retries when due.
- Check `WEBHOOKS_WORKER_ENABLED` / `PROVISIONING_WORKER_ENABLED` are not `false`.
- Webhook endpoints must be public HTTPS. Private and internal addresses are refused.
- For Slack, check the SCIM token in the app's settings is still valid (Slack needs a
  Business+ plan for SCIM).
- For Zoom, check that the Server-to-Server OAuth app is still activated in the Zoom App
  Marketplace. "Invited" is not an error: the person hasn't accepted Zoom's email yet.

## Rotate a secret

Change the value in Render, the service restarts. What each rotation does:

| Secret | Effect of changing it |
| --- | --- |
| `SESSION_SECRET` | Everyone is signed out. Use it to end all sessions after a suspected leak. |
| `DATA_ENCRYPTION_KEY` | Every stored secret becomes unreadable: company AI keys, sign-out connector logins, Slack tokens, Zoom keys, webhook signing secrets. They must all be entered again. Only rotate if it leaked. |
| Database passwords | Reset the role's password in Neon, update `DATABASE_URL` / `MIGRATION_DATABASE_URL` (and Outline's) in Render. |
| Google / Entra client secret | Make a new secret in Google Cloud / Entra, update Render, then delete the old one. Entra secrets expire; note the expiry date. |
| Stripe keys | Roll in the Stripe dashboard, update Render. Webhook secret too if the endpoint was remade. |
| `CLOUDFLARE_AI_TOKEN` | Make a new token (Workers AI Read and Edit only), update Render, delete the old. |
| An app's client secret | Apps, row menu, rotate, paste into the app (Grafana/Outline env in Render). |
| OIDC signing key | See [ops.md](../ops.md), threat 12. Old key stays in JWKS for 24 hours. |

## A secret leaked

1. Rotate it (table above). Do this first.
2. If it was in git, rotating is the fix. Rewriting history does not help once it was
   pushed to a public repo.
3. Check Audit and the Render/Neon logs for use you do not recognise.
4. If personal data may have been exposed, follow the breach routine in
   [gdpr.md](../gdpr.md#breach-routine). Customers must be told without undue delay.
5. Write down what happened in [7. Decision log](07-decisions.md) or a private note.

## Someone must lose access right now

People, row menu, **Disable** (or ask Claude through the MCP connector and approve it
under AI tools). This ends their dashboard session, blocks every app sign-in, sends
back-channel logout where set up, and runs sign-out connectors. Check Audit for the
result per app.
