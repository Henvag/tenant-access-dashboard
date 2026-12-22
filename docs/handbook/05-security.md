# 5. Security

The goal, in Henrik's words from 2026-11-29: the app should be bullet proof. This page
is the short version of how it is protected and what is still open. Detail lives in
[ops.md](../ops.md) (threat list) and the reports linked below.

## The main promises

1. **One company can never see another company's data.** Row-level security in Postgres,
   explicit `tenant_id` filters in code, a database role that cannot skip RLS, and a
   start-up check that refuses to run otherwise. Tested by `test_rls.py` and
   `test_pentest_isolation.py`.
   A few tables with a `tenant_id` are left without RLS on purpose; see
   [Tables without RLS](#tables-without-rls).
2. **Only the real owner of an email gets in.** Only verified emails from Google and
   Microsoft. Microsoft work accounts need the `xms_edov` claim. Accounts are never linked
   across providers by email (blocks "nOAuth" takeover).
3. **Nobody can claim a domain they cannot sign in with.** A company is created by
   signing in with an address on that domain. Shared mail domains (gmail.com,
   hotmail.no and many more) give private workspaces instead.
4. **Switched-off people are out everywhere,** checked on every request and every app
   sign-in.
5. **The audit log cannot be quietly edited.** Each company's events form a hash chain;
   "Check for changes" on the Audit page finds edits. See [audit-chain.md](../audit-chain.md).
6. **Secrets are never stored in plain text.** App client secrets, AI tool tokens and
   codes are hashed. Keys we must use again (AI keys, connector logins, Slack token, Zoom keys,
   webhook secrets) are encrypted with `DATA_ENCRYPTION_KEY`.
7. **The public demo cannot leak or be changed.** Every write from a demo session gets
   `403 demo_read_only`.

## Tables without RLS

Checked 2026-12-04. Every table with a `tenant_id` is under forced RLS except these.
`test_every_tenant_table_has_forced_rls` in `test_rls.py` fails if a new table is added
without RLS and without a line here. Every API query on these tables filters on
`tenant_id` in code.

| Table | Why no RLS |
| --- | --- |
| `company_invite_tokens` | The public invite link is looked up by token before the company is known. The token is the whole row. |
| `partner_invites` | Sign-in matches open invites by verified email before the company is known, then accepts invites for several companies in one transaction. |
| `tenant_domains` | Sign-in maps an email domain to its company. |
| `identity_memberships` | Sign-in and the company switcher read which companies an identity may enter. No names or emails. |
| `oauth_client_lookup` | Public `client_id` to company index, read first on every app sign-in. No secrets. |
| `webhook_outbox`, `provision_outbox` | The background workers find due work without a company, then update rows for several companies in one transaction. Only ids, due times and the last error. |

Tables without a `tenant_id` are shared by all companies and have nothing to scope:
`tenants` (read by domain and id at sign-in), `signing_keys` (the OIDC token key, one
for everyone), `mcp_clients` (MCP clients registered once for all companies),
`ended_sessions` (hashes of signed-out sessions, checked before the company is known) and
`alembic_version`.

## AI and MCP rules

- An MCP token or OAuth grant belongs to one company and acts as the admin who made it.
- Read-only or read and write, and each token can be limited to certain tools.
- A write tool added later is not switched on for existing tokens by itself: a token
  set to "all tools" needs it named (`OPT_IN_TOOLS` in `app/mcp/server.py`). Only
  `deactivate_user` is part of "all tools". Read tools are added to "all tools".
- Never over MCP: role changes, tokens, the approval setting, domains, webhooks,
  billing, deleting anything.
- `deactivate_user` over MCP only creates a request. An admin approves it under AI tools
  (expires after 24 hours). Only the owner can turn approval off; it is on by default.
- `reactivate_user`, `grant_app_access` and `remove_app_access` are opt-in per token and
  always wait for approval, also when approval is off for deactivations, because they can
  widen access. The person and the app are checked again when an admin approves.
- Approve all covers only the requests the admin had on screen, so a request that arrives
  in between is never approved unseen.
- Everything a tool returns is cleaned (`app/mcp/safe.py`) because names, emails and audit
  details are written by people and could carry instructions to the model.
- Ask answers never load images, for the same reason.
- Anyone can register an MCP client and call it "Claude". The consent page goes by the
  return address: unknown ones get a warning and a box to tick. See [mcp.md](../mcp.md).

## Sessions and limits

- A session ends 12 hours after the sign-in, or at sign-out, also for copies of the cookie
  (`app/auth/session.py`). Read the session with `read_login_session`, never straight from
  the cookie.
- An AI tool's refresh token works once. If an old one comes back more than a minute later,
  someone may have copied it, so the connection ends and the audit log says why.
- Does something have a limit per company? Call `lock_tenant` (`app/auth/rls.py`) before
  counting, or requests sent at the same moment get past it.

## Logos and invite links

- A logo's type is read from its bytes. An SVG can carry scripts and outside links, so it
  is rebuilt from a list of allowed drawing parts, both when stored and when served
  (`app/logo.py`).
- The company invite link stops working 30 days after it was made. "Copy invite link" then
  makes a new one. The link only shows the company's name and logo; it never lets anyone
  in without an email on the company's domain. Invites to outside admins last 7 days.

## What a page may load

Every response has a Content-Security-Policy (`app/security_headers.py`). The browser then
refuses scripts we did not write, even if someone manages to get one into a page.

- API answers and files allow nothing.
- The dashboard and public pages run scripts from our own address and Cloudflare Web
  Analytics. Inline scripts in the built pages are found at start-up and allowed by their
  hash, so changing one needs no extra step. An `onclick="..."` in HTML never runs.
- The AI consent page and the SAML hand-over page have their own, narrower policies.
- Adding a service that loads a script, image or font from its own address, or that the
  browser calls? Add that address to `pages_policy`, and check the browser console.
- The edge Worker stores these headers with each page. A new policy reaches the front page
  within about ten minutes of a deploy.

## Outbound requests

Webhooks, sign-out connectors, back-channel logout and SCIM call addresses that admins
type in. `app/safe_http.py` looks the name up once, refuses private and internal
addresses, and connects to exactly that address (blocks SSRF and DNS rebinding).

## Reviews so far

| Date | What | Result |
| --- | --- | --- |
| 2026-10-31 | Security review (code and production setup) | RLS was off in production because the app used `neondb_owner` (has BYPASSRLS). Fixed same day with the `tenant_app` role and a start-up guard (PR #4). nOAuth and open company creation fixed (PR #6). Encryption key split, real client IP, 12 hour sessions (PR #8). |
| 2026-11-29 | MCP hardening | Approval for AI deactivation (PR #62), per-token tool limits (PR #63), audit hash chain (PR #64), approval as a company setting (PR #65). |
| 2026-11-29 | End-to-end security test on a staging copy | No cross-company leak. Ten fixes (SSRF, per-company SAML certificate, more personal mail domains, Ask images, body size cap and more), PR #66. Report: [security-test-2026-11.md](../security-test-2026-11.md). |
| 2026-12-22 | Deeper security test on a local copy: races, copied cookies and keys, odd input | No cross-company leak. Eight fixes, three of them medium (sign-out, session limit, reused refresh tokens). Report: [security-test-2026-12.md](../security-test-2026-12.md). |

## Known open items

- First verified person on a domain becomes its owner, even with a personal Google
  account on a work address. Kept on purpose (2026-11-29) so small firms are not blocked.
  "Company accounts only" is there for those who want it.
- With AI approval off, a prompt injected into the model could deactivate someone. That is
  why it is on by default and owner-only to turn off.
- No load test yet. Plan: on a separate Render copy, never on production.
- Migration `011` contains old OIDC client secrets from early on. Those clients no longer exist. Never commit
  new ones.

## Personal data

Teknologihjelpen is the processor for customer data and the controller for website visits
and billing. Retention, people's requests and the breach routine: [gdpr.md](../gdpr.md).
The public pages are `/privacy`, `/personvern`, `/dpa` and `/databehandleravtale`; keep
them in step with what the code does.

## Before you merge something security-related

- Does it add a table? It needs RLS and a `tenant_id` filter. If it must be read before
  the company is known, add it to [Tables without RLS](#tables-without-rls) with a reason.
- Does it call an address an admin typed? Use `safe_http`.
- Does it show text people wrote to a model? Clean it.
- Does it add a table with a `tenant_id`? Add it to the company data download, or to the list
  of what is left out (`app/auth/company_export.py`). A test checks this.
- Does it store a secret? Hash it if you only compare it, encrypt it if you must use it.
- Does it add an outside service? Update the privacy page and DPA in the same pull
  request, and [8. Accounts and services](08-accounts-and-services.md).
