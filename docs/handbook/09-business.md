# 9. Business

The facts about the company behind Tenant Access. This repo is public, so this page
only holds what is already public. Plans, targets, customer names and numbers belong in
a private place.

## The company

- **Seller and operator:** Teknologihjelpen, a Norwegian sole proprietorship
  (enkeltpersonforetak, ENK), org. no. 829 416 042, registered 2022-06-24.
- **Contact:** post@teknologihjelpen.no
- **Website:** https://teknologihjelpen.no (the company), https://tenantaccess.me (the
  product).
- Under GDPR, Teknologihjelpen is the processor (databehandler) for customer companies'
  data and the controller for website visits and billing. See [gdpr.md](../gdpr.md).

## Pricing

Per company, in NOK, not per user.

| Plan | Monthly | Annual (Vipps) | People | Apps | Audit history shown |
| --- | --- | --- | --- | --- | --- |
| Free | 0 | 0 | 10 | 3 | 14 days |
| Team | 99 kr | 990 kr | 50 | 15 | 90 days |
| Business | 249 kr | 2,490 kr | 250 | 25 | 365 days |

- Outside admins (an IT firm looking after the company) are free and do not use seats.
- Ask has a daily question cap per plan (20 / 100 / 300).
- Source of truth for limits: `backend/app/billing/plans.py`. Keep this table, the
  landing page, the comparison tables in `frontend/src/compare/` and
  [billing.md](../billing.md) in step with it.

## Legal pages

| Page | English | Norwegian | Code |
| --- | --- | --- | --- |
| Privacy | `/privacy` | `/personvern` | `frontend/src/PrivacyPage.tsx` |
| Data processing agreement | `/dpa` | `/databehandleravtale` | `frontend/src/DpaPage.tsx` |
| Terms of service | `/terms` | `/vilkar` | `frontend/src/TermsPage.tsx` |

The DPA and terms have not been read by a lawyer yet. Do that before the first paying
customer relies on them.

## How we describe it

- Plain words, no slogans. Say what it does.
- One sentence says which Tenant Access this is, the same everywhere (FAQ, JSON-LD, README,
  GitHub description, `llms.txt`, comparison pages, directory listings): "Tenant Access
  (tenantaccess.me) is sign-in and access control for self-hosted tools, made by
  Teknologihjelpen in Bergen, Norway."
- "In Claude's connector directory", never "official" or "verified".
- Hosting: say "stored in Frankfurt, Germany". Do not say that data never leaves the EU:
  Render, Neon and Cloudflare are American companies.
- Do not call untested integrations "works with" without saying they are new. See the
  status table in [6. Integrations](06-integrations.md).

## Where the plans live

Go-to-market plans, targets and outreach notes are kept outside this public repo (in
Henrik's private notes). When a plan becomes a decision that affects the product, add a
dated line to [7. Decision log](07-decisions.md).
