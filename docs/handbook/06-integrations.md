# 6. Integrations

How Tenant Access connects to other systems. Rule of thumb: **OpenID Connect for
self-hosted tools, SAML (sign-in) plus SCIM (accounts) for cloud tools.** In practice it
depends on what each app supports.

## Status at a glance

| Integration | Built | Tried live |
| --- | --- | --- |
| Sign in with Google | Yes | Yes |
| Sign in with Microsoft (Entra, personal and work) | Yes | Yes |
| OIDC provider: Grafana | Yes | Yes, demo on Render |
| OIDC provider: Outline | Yes | Yes, demo on Render |
| OIDC provider: Gitea, any OIDC app | Yes (catalog template / custom) | Gitea 28.5 and Keycloak, local installs (2026-12-22) |
| SAML identity provider: Slack, custom | Yes (PR #39) | BookStack, Keycloak and GitLab, local installs, and the public test site sptest.iamshowcase.com (2026-12-22). Not Slack |
| Slack account provisioning (SCIM) | Yes (PR #37) | No, simulated API only |
| Zoom account provisioning (Zoom user API) | Yes (PR #82) | No, simulated API only |
| Sign-out connectors: Grafana, Outline, Gitea | Yes (PR #32) | Yes, local installs: Grafana 11.4 and 13.4, Outline 1.10 and 1.14, Gitea 28.5 (2026-12-22) |
| Back-channel logout (OIDC) | Yes | Yes, Keycloak, local install (2026-12-22) |
| Webhooks (Standard Webhooks) | Yes (PR #14) | Tested in CI |
| Stripe billing, card | Yes | Yes, subscriptions work |
| Stripe billing, Vipps for a year | Yes, switched off | No, waiting for Stripe to say if we may use it |
| MCP server for AI assistants | Yes (PRs #51, #52) | Yes, Claude connector directory |
| Ask on Cloudflare Workers AI | Yes (PR #43) | Yes |

"Local install" means the real app, run on a test machine with made-up people. No customer
has used it yet. "No" means it should work but the first real customer setup is also the
first real test. Do it together with them and watch Audit.

## Signing people in (we are the client)

- Google: OAuth client in Google Cloud. Redirect `https://tenantaccess.me/auth/callback`.
- Microsoft: app registration in Entra, multi-tenant plus personal accounts, tenant
  `common`. Optional claims `email` and `xms_edov` on the ID token. Without `xms_edov`,
  work accounts are refused.
- Setup steps: [README, Google and Microsoft Entra](../../README.md#google).

## OpenID Connect provider (apps sign in through us)

- Discovery at `/.well-known/openid-configuration`, keys at `/.well-known/jwks.json`.
- Authorization code flow, PKCE when the app sends it, exact redirect URI match, codes
  single-use for 60 seconds, tokens for 1 hour, no refresh tokens.
- Claims include `email`, `name`, `preferred_username` and `role` (`owner` / `admin` /
  `member`), so apps can map roles. Grafana maps them to Admin / Editor / Viewer.
- Per app: who may use it (everyone, admins, or picked people).
- The browser part (`/oauth/authorize`) must use `https://tenantaccess.me`. Server-to-server
  parts (token, userinfo) can use the `onrender.com` address.
- Setup for Grafana and Outline: [README, Deploy](../../README.md#grafana-as-a-relying-party).

## SAML identity provider (cloud apps)

- Endpoints `/saml/{client_id}/metadata`, `/sso`, `/launch`, `/certificate.pem`.
- Response and assertion signed, one certificate per company (since PR #66; apps made
  before that need the new certificate pasted once).
- Only the registered ACS URL gets a response.
- Some apps refuse a sign-in that starts from the tile on Overview (Keycloak does). Set the
  launch URL to the app's own address, so the sign-in starts there instead.
- There is no sign-out for SAML apps. A disabled person can't sign in again, but an open
  session lasts until the app ends it (seen in BookStack). The audit entry says so.
- Slack needs a paid plan for SAML. Template: entity `https://slack.com`, ACS
  `<workspace>/sso/saml`.

## Account provisioning (Slack, Zoom)

Tenant Access pushes changes to the app. Giving someone access creates the account;
removing access or switching them off deactivates it; switching back on reactivates it.
Each push is queued, retried for about 7 hours, and shows in Audit as
`app_account_changed`. Accounts made by hand in the app, for people who never had access
through Tenant Access, are left alone.

| | Slack | Zoom |
| --- | --- | --- |
| Plan needed | Business+ or Enterprise | Pro or higher |
| How we talk to it | SCIM 2.0 | Zoom's own user API (not its SCIM, which needs Business and SSO) |
| Credential | User token with the `admin` scope | Account ID, client ID and client secret from a Server-to-Server OAuth app |
| New account | Active at once | An emailed invitation. Shown as Invited until accepted, checked once a day |
| Access ends | Account deactivated | Account deactivated, or the invitation withdrawn if not accepted yet |
| Sign-in through us | SAML template | No, accounts only |

Setting up Zoom, in the company's own Zoom account:

1. At marketplace.zoom.us choose Develop, then Build app, then Server-to-Server OAuth.
2. Add the scopes `user:read:user:admin`, `user:write:user:admin`,
   `user:update:status:admin` and `user:delete:user:admin`. We check them when the keys are
   saved. The last one is only used to withdraw invitations; we never delete an account.
3. Activate the app, and paste the account ID, client ID and client secret into the Zoom
   app's settings in Tenant Access.

Good to know about Zoom:

- New accounts are Basic (free). Paid licences are given out in Zoom, and Zoom removes the
  licence when an account is deactivated.
- An invitation that runs out (about 30 days) is not sent again by itself. The person shows
  as Failed, and "Check everyone now" sends a new one.
- Zoom doesn't let an API deactivate a Zoom admin. That shows as Failed with the reason.

## Sign-out connectors

When someone is switched off, Tenant Access can also act inside the app with an admin
credential the company saves (checked before saving, stored encrypted):

| App | Credential | What happens |
| --- | --- | --- |
| Grafana | Server admin username and password (Grafana refuses service account tokens for this) | Sessions revoked |
| Outline | Admin API key with full access | User suspended, reactivated on re-enable. Their own API keys stop working and have to be made again |
| Gitea | Admin token with read and write access to admin | Login prohibited, allowed again on re-enable. Also stops their access tokens, git over HTTPS and SSH |

Results show per app in Audit: `logged_out`, `suspended`, `already_suspended`,
`no_account`, `failed`, `restored`. `already_suspended` means someone had suspended the
person in the app before; re-enabling them in Tenant Access leaves that alone. Saving a key
checks that it can change users, by asking the app to change one that doesn't exist.

## Webhooks

Up to 3 HTTPS endpoints per company, choose which audit events. Signed with Standard
Webhooks headers (any Standard Webhooks library can verify). Retries for about 7 hours,
log kept 30 days. Private addresses refused.

## Domains

Extra company domains are proved with a TXT record at `_tenant-access.<domain>`, checked
over DNS-over-HTTPS. Max 5 per company. A domain belongs to one company only.

## AI assistants (MCP)

Remote MCP server at `https://tenantaccess.me/mcp`. Listed in Claude's connector directory
as a community connector (https://claude.ai/directory/connectors/tenant-access). Say "in
Claude's connector directory", never "official" or "verified". Setup for Claude, Claude
Code and Codex: [mcp.md](../mcp.md). The OpenAI (ChatGPT/Codex) directory listing is
prepared but not submitted.

## Billing

Stripe Checkout for card subscriptions. Vipps for annual one-off payments is built but
switched off: Stripe lists Vipps for sales to consumers only, and our customers are
companies.
Webhook at `/billing/webhook`. The plan follows the Stripe subscription's price. See
[billing.md](../billing.md).
