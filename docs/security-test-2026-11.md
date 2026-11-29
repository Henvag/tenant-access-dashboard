# Security test, 29 November 2026

End-to-end security test of Tenant Access on a staging copy: a local Postgres with the
same restricted app role as production (NOBYPASSRLS, so row-level security applies),
two test companies (Acme and Rival) and no real data. Nothing was sent to the live site
or to Neon. Load was not tested against production (one free Render instance).

## What was tested

- **Company isolation.** Every route that takes an id was called with each of Acme's ids
  (people, apps, AI tools, AI requests, domains, webhooks, partner invites, app client
  ids), as Rival's owner, as Acme's plain member and signed out. Every list endpoint was
  read as Rival's owner. Forged session cookies (other company, raised role, wrong key),
  a Rival MCP token with Acme's company prefix, Acme's app with Rival's secret, and
  Rival's owner opening Acme's app. Nothing reached Acme. This now runs as
  `backend/tests/test_pentest_isolation.py`.
- **Sign-in.** Google and Microsoft verified-email rules (nOAuth), identity linking,
  company registration by domain, managed-account policy, partner invites, sessions,
  company switching, demo read-only.
- **OpenID Connect provider and SAML.** Redirect URI matching, PKCE, single-use codes,
  token audiences, userinfo, SAML ACS and issuer checks, signing keys.
- **MCP server and its OAuth.** Token format and company scoping, read vs write, per-token
  tool limits, approval of deactivation (including the new "approval off" setting),
  consent page (nonce, framing), dynamic client registration, refresh rotation, output
  cleaning against prompt injection.
- **Outbound requests.** Webhooks, sign-out connectors, back-channel logout, SCIM.
- **Billing.** Stripe webhook signature, plan changes.
- **Other.** Rate limits, request sizes, security headers, audit hash chain, logo upload,
  CSV export.

## Fixed in this change

| Severity | Finding | Fix |
| --- | --- | --- |
| Medium | Back-channel logout URLs were sent to without any address check, so an admin could make the server POST to internal addresses such as `169.254.169.254` or `127.0.0.1`. Webhooks and sign-out connectors checked the address, but the name was looked up again for the real connection, so a DNS name that changes its answer (DNS rebinding) could slip past. | `app/safe_http.py`: outbound calls to admin-typed addresses resolve the name once, refuse any non-public answer, and connect to exactly that address (TLS still checks the real name). Logout URLs must also be public when saved. |
| Medium | SAML responses for every company were signed with one shared certificate. An app that checks only the signature, not the issuer, would accept a response another company signed. | One certificate per company (migration 033). Existing SAML apps need the new certificate pasted in once; none are connected to a real app yet. |
| Medium | Only 10 personal mail domains were known. Someone on `hotmail.no`, `live.no`, `yahoo.no` and similar could register that domain as "their company", and everyone else on that provider would then sign in to it. | Longer list, plus Microsoft/Yahoo/GMX/AOL/Yandex on any country domain. Those addresses get a private workspace. |
| Medium | Ask answers rendered Markdown images. Ask reads names and audit details that people can write, so a planted instruction could make the answer load an image whose address carries company data to another site. | Images in Ask answers are shown as their alt text and never loaded. |
| Low | Any admin could turn off approval for AI deactivations. | Only the owner can turn it off; any admin can turn it back on. |
| Low | No cap on request body size; several endpoints read the whole body before checking who is asking. A few large uploads to the Render address could run the 512 MB instance out of memory. | 1 MB cap on every request (`app/body_limit.py`). |
| Low | Rate-limit memory kept one entry per address forever. | Quiet addresses are forgotten. |
| Low | `/docs`, `/redoc` and `/openapi.json` listed every route in production. | Off in production. |
| Low | A plan change made in Stripe kept the old plan, because the plan came from checkout metadata. A one-time checkout counted before payment had arrived. | Plan follows the subscription's price; unpaid one-time checkouts wait for `async_payment_succeeded`. |
| Low | No Content-Security-Policy or HSTS. | `frame-ancestors 'none'; base-uri 'self'; object-src 'none'` on every response, HSTS (one year) in production. A full script policy is left for later, since it needs testing against the Cloudflare analytics script. |

## Checked and fine

Company isolation (RLS plus explicit company filters), forged or altered sessions,
nOAuth and cross-provider linking, OIDC redirect/PKCE/code reuse, MCP token scoping,
read-only tokens, per-token tool limits, the consent page, Stripe signatures, CSV
formula injection, SVG logo served sandboxed, X-Frame-Options, audit chain.

## Left as decisions or later work

- **Who may register a company domain.** The first person with a verified address on a
  domain becomes its owner, including a personal Google or Microsoft account on a work
  address. Requiring a managed account (Google Workspace or Entra) to register would
  stop squatting but would also block small firms that use personal accounts on their
  own domain. "Require company-managed accounts" is off by default.
- **Approval off means no human check.** With approval off, a prompt injected through
  names or audit details could lead an AI client to deactivate someone at once. Keep it
  on unless the AI client always confirms with the person.
- **Open client registration for MCP.** Anyone can register a client with any HTTPS
  redirect address and send an admin a link. The consent page shows where the browser
  returns to; a stronger warning for unknown hosts could help.
- **Sign-out is a plain link (GET /auth/logout).** Another site can sign a person out.
  Harmless beyond the annoyance.
- **Load test.** Not run against production. A load test needs a separate Render
  service, or a paid instance.
