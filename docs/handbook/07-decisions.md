# 7. Decision log

Why things are the way they are. Newest at the bottom of each section is fine; keep the
date on every line. Add a line when a decision is made, and when one is reversed, say so
here instead of deleting the old line.

Format: **date, decision.** Why. (Link if there is one.)

## Hosting and infrastructure

- **2026-10-31, database moved from Render Postgres to Neon (free).** Render's free
  Postgres expired after 30 days and took the site down. Hosting should stay free while
  there are no paying customers. Neon region aws-us-west-2 to sit next to Render Oregon.
  Old data was not migrated.
- **2026-10-31, app runs as a restricted `tenant_app` database role.** Neon's owner role
  bypasses RLS, so isolation was not enforced until this. Owner only for migrations.
- **2026-10-31, Fly.io paused.** One host is enough for now. `fly.toml` kept.
- **2026-11-01, stay hosted in Oregon, USA.** Moving to the EU was considered and rejected.
  Do not pitch EU hosting. The privacy page and DPA state the US hosting and the transfer
  basis (standard contractual clauses).
- **2026-12-22, move the app and database to Frankfurt (reverses 2026-11-01).** Few
  customers yet, so the move is cheap now, and customer data ends up in the EU. App and
  database move together: in a test with only the database moved, every request took over a second.
- **2026-11-03, start-up preflight before migrations (PR #21).** After the
  `022_deletion` outage. A version only migrates after it has shown it can start.
- **2026-11-26, no 24/7 pinger to keep Render awake.** The free hours are shared with
  four other free services in the same Render workspace.
- **2026-11-27, Cloudflare Worker serves the public pages (PR #29).** So visitors and
  search engines do not hit a sleeping Render. Remove its routes once Render is paid.
- **2026-11-28, Render stays the platform to grow on.** Paid Starter first, then bigger.
  Moving the app to Cloudflare Workers was rejected (would be a full rewrite).
- **2026-12-01, nothing may query the database on a timer.** Neon's free compute only
  lasts the month if it scales to zero. `/health` is liveness only (`/health/db` checks the
  database) and the outbox workers wait for a doorbell instead of polling every 5 seconds.
- **Pending: pay for Render (about 7 USD/month)** once employers or IT firms start using
  it. Then remove the edge Worker routes and do the load test on a separate copy.

## Product

- **2026-10-31, read-only public demo company** instead of making visitors register.
  Locked down on the server, not just in the UI.
- **2026-11-01, focus: Norwegian 5 to 50 person companies with self-hosted tools, and
  their IT firms.** Not general SSO. Pitch self-hosted apps and offboarding.
- **2026-11-01, partner mode is free.** Outside admins: max 3 per company, always admin,
  never owner, invited by exact email.
- **2026-11-01, prices per company in NOK**, not per user.
- **2026-11-01, SAML dropped. 2026-11-28, reversed:** SAML built for cloud apps (PR #39)
  because Slack and Zoom only take SAML.
- **2026-11-27, offboarding first, HR integration later.** "Deactivate everywhere" plus
  audit is step one. HR-system (joiner/mover/leaver) integration later.
- **2026-11-28, Slack provisioning before Zoom.** Built against a simulated API; no paid
  Slack or Zoom while building.
- **2026-12-22, Zoom accounts through Zoom's own user API (PR #82), not its SCIM.** The
  user API works from the Pro plan; SCIM needs Business and single sign-on. New accounts
  are invitations for free Basic users, so Tenant Access never spends a customer's paid
  licences. We never delete a Zoom account, only deactivate it or withdraw an invitation.
  Built against a simulated API. The daily check of open invitations is one database wake
  a day, and only while an invitation is open.
- **2026-11-28, Ask on by default with a built-in model on Cloudflare Workers AI.** Free
  Google AI Studio keys may not be used for users in the EEA, so asking Norwegian firms to
  paste one would break Google's terms.
- **2026-11-28, Agents tab removed, MCP server built instead (PR #51).** Let people use
  the AI assistant they already have.
- **2026-11-29, AI deactivation needs admin approval** (PR #62), and approval is a company
  setting, on by default, owner-only to turn off (PRs #65, #66).
- **2026-12-22, AI tools can ask for more access changes:** reactivate a person, give or
  remove access to an app. Each is switched on per token and always waits for an admin,
  whatever the approval setting says, because a mistake here can give access. Role
  changes, tokens, settings, billing and deleting stay out of MCP.
- **2026-11-29, company domain claiming stays as is.** First verified person on a domain
  owns it, even with a personal account on a work address. Requiring managed accounts
  would block small firms. "Company accounts only" stays optional.
- **2026-12-04, RLS on SAML certificates; seven company tables stay without RLS.** The
  SAML keys are private keys and are only used after the company is known, so they got
  forced RLS (migration 034). Invite, domain, membership, client lookup and outbox tables
  are read before a company is known or by workers across companies, so they rely on
  `tenant_id` filters instead. List and reasons: [5. Security](05-security.md#tables-without-rls).
- **2026-12-22, audit events are deleted after 12 months, the same on every plan.** They
  hold names, IP addresses and sign-in times, and GDPR does not allow keeping them for
  ever. 12 months is the longest any plan shows. Deleting at each plan's own limit (14 days
  on Free) was rejected: a lapsed card would destroy a year of history overnight. Off
  switch: `AUDIT_RETENTION_ENABLED=false`. How it fits the tamper check:
  [audit-chain.md](../audit-chain.md#scheduled-deletion-of-old-events).
- **2026-12-22, the company data download has the whole audit log,** also events older than
  the plan shows. The customer is the controller and may have all of its data. Owner only.
- **2026-12-22, unknown AI tools get a warning instead of being blocked.** Only Claude,
  ChatGPT and Cursor callback addresses count as known. Blocking the rest would shut out
  new tools; the warning, read only by default and a box to tick stop a quick wrong click.
- **2026-12-22, company invite links last 30 days,** counted from when they were made, so
  no database change was needed. Links older than that stopped working on release.
- **2026-12-22, the browser only runs our own scripts and Cloudflare's analytics.** Allowed
  by hash, not by a random code per visit, because the edge Worker serves stored pages.
  Inline styles stay allowed, since the prerendered pages use them.
- **2026-11-29, load test later, on a separate Render copy,** never on production, after
  Render is paid.
- **2026-12-22, signing out is remembered on the server.** A signed cookie alone cannot be
  called back, so a copy kept working. We store only a hash of the session, and look it up
  on each request, instead of moving whole sessions into the database.
- **2026-12-22, a reused refresh token ends the AI tool's connection,** after a minute of
  leeway for tools that send the same request twice.

## Marketing and analytics

- **2026-11-03, Cloudflare Web Analytics only.** Cookieless, no consent banner needed. No
  Google Analytics or ad pixels without a consent banner (ekomloven § 3-15).
- **2026-11-26, paid ads are premature** until there are paying customers. SEO first.
- **2026-11-27, Norwegian pages get their own addresses** (`/no`, `/personvern`...) so
  Google indexes them, and the landing is prerendered.
- **2026-12-10, say plainly which "Tenant Access" this is.** Other products share the name
  (keyless entry for rental homes, a property-management feature), and AI assistants and
  search mixed them up. The front pages carry schema.org JSON-LD (Teknologihjelpen as the
  maker, the app, the site and the FAQ; `structuredData` in `frontend/src/prerender.tsx`),
  a "Who makes Tenant Access?" FAQ answer and a footer link to teknologihjelpen.no. Keep
  the JSON-LD free of anything that changes per response, or the edge Worker re-stores
  the page on every fetch. Henrik agreed to name Teknologihjelpen and Bergen.
- **2026-12-10, Cloudflare Crawler Hints on, AI crawlers allowed.** Crawler Hints sends
  IndexNow pings so Bing (which ChatGPT search and Copilot use) hears about changed pages;
  Bingbot had made 0 requests in the 7 days before. In AI Crawl Control, keep every
  crawler allowed and leave "Block AI bots" off. Markdown for Agents (Pro plan) and
  Search for Agents (beta) are not needed for a site this size.
- **2026-12-22, comparison pages that say when the other product is better.** `/compare` has
  Cloudflare Access, Entra ID Free, and authentik and Keycloak (`frontend/src/compare/`).
  Prices and limits of the others were checked that day against their own pages, which each
  page links to; check them again when they are a few months old. The closing section,
  `about-tenant-access.md`, lists what speaks against Tenant Access: update it when the
  hosting stops sleeping or a customer has used the sign-out connectors.
- **2026-12-22, `/llms.txt` added.** It is for coding agents and AI assistants, not search
  ranking. A test now fails if a public page is missing from the edge Worker or sitemap.

## Design and writing

- **2026-10-31, the UI should not look AI-generated.** Design rules in
  [DESIGN.md](../../DESIGN.md). Read it before UI changes.
- **2026-11-01, no em dashes in any copy.** In Norwegian, write "En", not "Én".
- **2026-11-26, new logo:** a T-shaped key with a centre ring and one tooth, flat fjord
  green. In animation the key may swing once on a string and settle, never loop.
- **2026-11-26, plain text, no slogans.**

## Billing

- **2026-12-22, Vipps stays off until Stripe confirms it.** Stripe can't do Vipps
  subscriptions, and lists one-time Vipps for sales to consumers only. The code for paying a
  year with Vipps is ready behind `STRIPE_VIPPS_ENABLED`.

## Working habits

- **2026-11-07, standing OK to merge ready pull requests.**
- **2026-11-26, no AI attribution in commits** (no `Co-Authored-By` lines for Claude or
  Cursor). Existing ones in history stay; history is not rewritten.
- **2026-11-29, this handbook is the source of truth.** It should work without any AI
  tool. Update it in the same pull request as the change.

## Incidents

| Date | What happened | Fix |
| --- | --- | --- |
| 2026-10-31 | Render free Postgres expired, site down | Moved to Neon |
| 2026-10-31 | Found RLS not enforced in production (owner role) | `tenant_app` role, start-up guard |
| 2026-11-02 to 03 | Three deploys of `022_deletion` migrated and never opened their port; fallback version could not run on the newer database | Set `alembic_version` back, rolled back, then preflight (PR #21). Cause unknown. |
| 2026-11-27 to 28 | Google could not fetch the sitemap (Render asleep, 503) | robots.txt and sitemap.xml added to the edge Worker (PR #34) |
| 2026-11-30 | Cloudflare email: 50% of the daily KV free limit used. Email Obfuscation gave the new help mailto link a random code per response, so every refresh rewrote every page | Edge Worker ignores that code when comparing pages, refreshes every 10 minutes instead of every minute (wake stays at 1 minute), and passes visits to Render if KV fails |
| 2026-11-30 | Neon email: 80% of the monthly free compute used. Render's 5 second health check ran `SELECT 1`, and both outbox workers polled every 5 seconds, so Neon never scaled to zero while Render was up | `/health` without the database, `/health/db` for checks, workers wake on commit or when a retry is due |
| 2026-12-02 | Google search still showed the old icon. The icon files only came from Render, so a sleeping Render answered Google's favicon fetcher with a 503 page, and there was no /favicon.ico or PNG icon | favicon.ico, a 192px PNG and an apple-touch-icon added; all icon files served by the edge Worker |
| 2026-12-10 | A week later Google's https favicon cache still had the old swirl (http had the T-key) | Pages link the icon under new names (icon.svg, icon-48/96/192.png) so Google fetches it fresh |
| 2026-11-28 | Ask answers cut off / 502 | Model "thinking" ate the token limit; thinking turned off |
| 2026-12-22 | "Sign in with Microsoft" gave an error page. Authlib 1.10.0 (21 December) refuses metadata whose issuer does not match its address, and Microsoft's shared `common` address is like that. The version was not pinned, so the next build picked it up. Google was not affected | The expected issuer is registered, each token's issuer is checked against its own directory, and Authlib stays on 1.10.x until someone tests a newer one |
