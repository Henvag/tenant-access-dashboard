# 1. Product

## What it is

Tenant Access is sign-in and access control for one company's tools. A company
registers, its people sign in with Google or Microsoft, and an admin decides who can
open which app. Tenant Access is also the identity provider for those apps:

- **Self-hosted tools** (Grafana, Outline, Gitea, or any OpenID Connect app) sign people
  in through Tenant Access with OpenID Connect.
- **Cloud apps** (Slack) sign people in through Tenant Access with SAML, and Tenant
  Access can also create and deactivate their accounts (provisioning). For Zoom it only
  manages the accounts; people sign in to Zoom as before.
- **When someone leaves**, one switch deactivates them everywhere: their sessions,
  their app access, and where a sign-out connector is set up, their account inside the
  app.
- **Every sign-in, denial and change** goes in an audit log that is sealed as a hash
  chain, so later edits show up.

It also has an **Ask** box (questions about your own workspace, answered by a built-in
model) and an **MCP server** so an admin can use Claude, ChatGPT or Codex against the
workspace.

Live at https://tenantaccess.me. A read-only demo company (Nordlys Analytics) is one
click from the front page.

## Who it is for

- Norwegian companies of about 5 to 50 people that run their own tools.
- The IT firms (managed service providers) that look after those companies. An IT firm
  can be invited as an "outside admin" into each customer company for free (partner
  mode).

It is not trying to be general single sign-on for every company. The main competitor
answer is "we already have Microsoft" (Entra ID Free), so the pitch is self-hosted apps,
offboarding, Norwegian language and paperwork, and a flat price in NOK.

## Roles inside a company

| Role | Can do |
| --- | --- |
| Owner | Everything. The first person who signs in on the company's domain. Billing, deleting, promoting admins, turning off AI approval. |
| Admin | Manage apps, people (switch off members), audit, webhooks, AI tools. |
| Member | Sign in, open the apps they have access to, use Ask. |
| Outside admin | An admin from another company (an IT firm), invited by exact email. Max 3 per company, never owner, does not use a seat. |

## Plans

Free, Team (99 kr/month) and Business (249 kr/month), with limits on people, apps and
how far back the audit log shows. Details in [billing.md](../billing.md) and
[9. Business](09-business.md).

## Languages

The interface, front page, privacy page, data processing agreement and terms are in
English and Norwegian (bokmål). Norwegian pages have their own addresses (`/no`,
`/personvern`, `/databehandleravtale`, `/vilkar`, `/no/guider`). The comparison pages
(`/compare`) are in English only.

## Getting help

People write to post@teknologihjelpen.no (Teknologihjelpen runs the service). The address
is in one place, `frontend/src/contact.ts`, and shows as "Need help?" at the bottom of the
dashboard sidebar (address hidden on phones, the link stays) and as "Help and contact" in
the front page footer. The privacy page and data processing agreement name it in their text.

## What it is not (yet)

- Not tried against a paying Slack workspace or Zoom account: those are tested with
  simulated APIs only. SAML and the sign-out connectors work against real apps on a test
  machine, but no customer has used them yet.
- No device management, no on-prem Active Directory, no BankID.
- Hosted on free plans, so the server sleeps when idle (see
  [4. Runbooks](04-runbooks.md#site-is-slow-or-shows-application-loading)).
