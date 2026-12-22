# 8. Accounts and services

Every outside service Tenant Access depends on. **Names and purpose only.** Logins,
passwords, keys and recovery codes belong in a password manager, never here.

The account owner for all of these is Henrik (Teknologihjelpen). If someone else joins,
give them their own login where the service allows it, rather than sharing one.

## Running the product

| Service | What we use it for | Names to look for | Free plan limits that matter |
| --- | --- | --- | --- |
| **GitHub** | Code, pull requests, CI (Actions) | Repo `Henvag/tenant-access-dashboard` (public) | Actions minutes are free for public repos |
| **Render** | Hosts the dashboard and the demo apps | Workspace "HenvagDev". Services `tenant-access-dashboard-eu` (Frankfurt, the live one), `tenant-access-dashboard` (Oregon, suspended, but the live one reads its secrets from it in `render.yaml`), `tenant-access-grafana`, `tenant-access-outline`, key-value `tenant-access-outline-redis` | Free web services sleep after 15 min; 750 free hours a month shared across the workspace (other unrelated projects live there too) |
| **Neon** | Postgres database | Project `tenant-access-eu`, region aws-eu-central-1, database `neondb`, roles `neondb_owner` and `tenant_app`. The old project `tenant-access`, region aws-us-west-2, only holds `outline`, the Outline demo's live database | Monthly compute and storage caps; short restore window |
| **Cloudflare** | Domain `tenantaccess.me`, DNS, proxy and SSL, Web Analytics, edge Worker, Workers AI for Ask | Worker `tenant-access-edge`, KV namespace `tenant-access-edge-pages` | Workers AI 10,000 Neurons a day; KV 1,000 writes a day |
| **Google Cloud** | "Sign in with Google" OAuth client | The OAuth client and consent screen for Tenant Access | Free |
| **Microsoft Entra** | "Sign in with Microsoft" app registration | The Tenant Access app registration (multi-tenant + personal) | Free. Client secrets expire, note the date |
| **Stripe** | Card subscriptions, Vipps | Products Team and Business, monthly and annual NOK prices, webhook to `/billing/webhook` | Pay per transaction |

## Listings and visibility

| Service | What | State |
| --- | --- | --- |
| Claude connector directory | Tenant Access listed as a community MCP connector | Live since 2026-11-29 |
| OpenAI app/plugin directory | Listing for ChatGPT and Codex | Prepared, not submitted |
| mcpserver.no | Norwegian MCP server list | Asked to be listed on 2026-11-29 |
| MCP Registry | The public list many MCP directories copy from. Entry in `server.json`, published by hand with the GitHub Action "Publish to MCP Registry" | Published 2026-12-22 as `io.github.Henvag/tenant-access`, version 1.2.0 |
| Google Search Console | Search indexing for tenantaccess.me | Set up 2026-11-27, sitemap accepted |
| Bing Webmaster Tools | Same, imported from Search Console | Set up 2026-11-27 |

## Company and contact

| Service | What |
| --- | --- |
| Brønnøysundregistrene (Enhetsregisteret) | Teknologihjelpen ENK registration, website teknologihjelpen.no |
| teknologihjelpen.no | Company website, hosted on Netlify (DNS there too), repo `Henvag/Teknologihjelpen-heimeside` |
| post@teknologihjelpen.no | Public contact and support address (a mail forward). Used on the privacy page, DPA and the Claude listing |

## Related, not part of the product

| Service | What |
| --- | --- |
| henvag.github.io | Henrik's developer portfolio (repo `Henvag/Henvag.github.io`), shows Tenant Access as a case study |

## When adding a new service

1. Add a row here.
2. If it handles personal data, it is a subprocessor: update the privacy page and DPA in
   both languages in the same pull request, and tell paying customers first (the DPA
   requires notice).
3. Check that its data processing agreement is accepted on the account and covers EU
   standard contractual clauses. Do this check for all subprocessors once a year (see
   [gdpr.md](../gdpr.md)).
4. Turn on two-factor sign-in for the account.
