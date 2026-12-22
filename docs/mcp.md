# MCP server for AI tools

Tenant Access has an MCP server at `https://tenantaccess.me/mcp`. An admin can connect Claude Code, Codex or another MCP client to their company and ask things like "who hasn't signed in this month?" or "deactivate Ola everywhere".

## Tokens

An admin makes a token under **AI tools** in the dashboard. Each token has:

- a name, such as "Claude Code on my laptop"
- access: **read only** (people, apps, audit log) or **read and write** (can also ask for changes, such as deactivating people; an admin approves them in the dashboard)
- an expiry of 30, 90 or 365 days

The token acts as the admin who made it, in that company only. It stops working when it expires, when any admin revokes it, or when its owner is deactivated (their tokens are revoked as part of offboarding) or stops being an admin. Only a SHA-256 hash is stored. A company can have up to 10 active tokens.

A token looks like `ta_<tenant id>_<secret>`. The tenant part is not secret: the server uses it to scope row-level security to that tenant before it looks up the token's hash, so a token can never read another company's rows.

## Tools

| Tool | Access | What it does |
| --- | --- | --- |
| `list_people` | read | Email, name, role, active or deactivated, last sign-in. Optional `search` and `status`. |
| `get_person` | read | One person by `email`: role, status, last sign-in, the apps they can open and why, their accounts in connected apps, an open deactivation request, their 10 latest audit events. |
| `list_apps` | read | Apps that sign in through Tenant Access, who may open them, on or off. |
| `access_review` | read | Everyone with admin rights, active people with no sign-in for `inactive_days` (default 30) and how many apps they can open, deactivated people with an account still open in a connected app, app access waiting for people who never joined, and the connected AI tools. |
| `read_audit_log` | read | Recent audit events within the plan's retention. Optional `limit`, `since`, `event_type`, `email`. |
| `check_audit_chain` | read | Walks the audit hash chain, like **Check for changes** on the Audit page. Says whether an event was changed or removed. |
| `offboarding_status` | read | For a deactivated person (`email`): when and by whom, the result in each app (signed out, suspended, failed, no sign-out), their app accounts, AI tools left, and `check_by_hand`. |
| `list_my_requests` | read | Requests the token's admin made through any AI tool, newest first, with status pending, approved, rejected or expired. Optional `status`, `limit`. |
| `deactivate_user` | read and write | Asks to deactivate a person. Nothing happens until an admin approves it under **AI tools** in the dashboard (requests run out after 24 hours). Once approved it is the same as switching a person off in People: blocks sign-in, ends app sessions where supported, deactivates connected app accounts, revokes their AI tool tokens. Calling it again for the same person returns the open request. |
| `reactivate_user` | read and write, switched on per token | Asks to switch a deactivated person (`email`) back on. Same as **Enable** in People: they can sign in again with the role and app access they had. Their old AI tool tokens stay revoked. |
| `grant_app_access` | read and write, switched on per token | Asks to give a person (`email`) access to an `app` (its name or `client_id`). Only for apps open to assigned people, and only for active people who have joined. |
| `remove_app_access` | read and write, switched on per token | Asks to remove a person's access to an `app`. Only for apps open to assigned people. It blocks the next sign-in to that app; a session already open there can last until it runs out. |

The last three always wait for an admin's approval, also in a company that has turned approval off for deactivations. To switch them on, tick them under **Tools** on the token's row under AI tools.

Times are Norwegian time (Europe/Oslo), as ISO 8601 with the offset.

## Prompts

Ready-made tasks a client can offer, such as a slash command in Claude. They are only text for the model and use the tools above, with the same limits and approval. A prompt is listed only when the token may use every tool it needs.

| Prompt | Arguments | What it asks the model to do |
| --- | --- | --- |
| `offboard_person` | `email` | Look the person up, confirm with you, call `deactivate_user`, then report `offboarding_status`. Needs a read and write token. |
| `access_review` | `inactive_days` (optional) | Run `access_review` and write a short report with what to clean up, without changing anything. |
| `security_check` | none | Check the audit chain, group this week's failed sign-ins, list requests still waiting. |

## Audit

- `ai_tool_created` and `ai_tool_revoked` when a token is made or revoked.
- `ai_tool_used` for each read tool call, with the tool and token name.
- Each write tool writes `ai_action_requested` when it asks. Approving writes the normal event (`user_disabled`, `user_enabled`, `app_access_granted` or `app_access_revoked`), by the approving admin, with the token name under `via`. Rejecting writes `ai_action_rejected`.

## Safety

- The model never holds a credential and never names the company: the token or OAuth sign-in in the header decides who and where, and every query is scoped to that company in code and by row-level security.
- Changes wait for a person. A write tool only makes a request; an admin approves it in the dashboard, with that admin's own rules (only the owner can approve switching off another admin). Everything is checked again at approval: if the person or the app has changed in the meantime so that the request no longer fits, it is refused.
- A company can turn approval off under **AI tools** ("Require approval for AI deactivations"). It is on by default, only a person signed in to the dashboard can change it (no MCP tool can), turning it off asks for confirmation, and each change writes `ai_approval_changed`. With approval off, `deactivate_user` deactivates at once (status `deactivated`) and writes the usual `user_disabled` with `via`. The setting covers only deactivations: the other write tools can widen access, so they always wait.
- The AI tools page lists only requests still waiting (five at a time, then "Show more"), with **Approve all** and **Reject all**. Decided requests are in the audit log. Approve all first shows every request, covers only the ones on the page (one that came in since stays waiting), and skips and reports any the approving admin may not approve. A company can have up to 200 requests waiting; after that a tool is told to wait.
- Tool output is cleaned before the model sees it (`app/mcp/safe.py`): names, emails and audit details can carry text written to steer an AI, so control and invisible characters are removed, line breaks become spaces, strings are cut at 320 characters, and nested details keep only plain keys. Failed sign-ins are marked `email_verified: false`.
- A write tool added later is not switched on for existing tokens by itself. A token set to "all tools" covers every read tool and `deactivate_user`; any newer write tool has to be ticked under **Tools** on the token's row.
- Never over MCP: role changes, tokens, the approval setting, domains, webhooks, billing or deleting anything. Those stay in the dashboard.
- Each token or signed-in connection can be limited to some tools (**Tools** on its row under AI tools, or "Only allow some tools" when making a token). A tool it may not use is hidden from `tools/list` and refused if called. Changes write `ai_tool_changed`. Reconnecting a signed-in tool starts it with all tools again.
- Tool arguments are not logged. The audit log keeps the tool name and the token name.

## Connect

Claude Code:

```sh
claude mcp add --transport http tenant-access https://tenantaccess.me/mcp \
  --header "Authorization: Bearer ta_..."
```

Codex (`~/.codex/config.toml`):

```toml
[mcp_servers.tenant-access]
url = "https://tenantaccess.me/mcp"
bearer_token_env_var = "TENANT_ACCESS_TOKEN"
```

Then `export TENANT_ACCESS_TOKEN=ta_...` in the shell that runs Codex.

## Transport

Streamable HTTP, stateless: each POST carries one JSON-RPC message and gets one JSON answer. There is no SSE stream and no session id, so `GET` and `DELETE` return 405. Protocol versions 2025-11-25, 2025-06-18 and 2025-03-26 are accepted. Session cookies are never read on `/mcp`, only the bearer token.

On the free Render plan the service sleeps when idle, so the first call after a quiet spell can take up to a minute.

## Sign in with OAuth (claude.ai, ChatGPT, Codex)

Clients that support MCP authorization can connect without a pasted token. In Claude, open [Tenant Access in the connector directory](https://claude.ai/directory/connectors/tenant-access) and click Connect. In other clients, add the URL `https://tenantaccess.me/mcp`.

1. `/mcp` answers a request without a token with `401` and `WWW-Authenticate: Bearer resource_metadata="https://tenantaccess.me/.well-known/oauth-protected-resource/mcp"`.
2. That metadata (RFC 9728) names `https://tenantaccess.me` as the authorization server. Its metadata is at `/.well-known/oauth-authorization-server` (RFC 8414), and also in `/.well-known/openid-configuration`.
3. The client registers at `POST /oauth/register` (RFC 7591). Redirect addresses must be HTTPS, or HTTP to localhost for CLI tools. Public clients (`token_endpoint_auth_method: none`) and clients with a secret are both accepted.
4. The browser goes to `/oauth/authorize` with PKCE (S256 is required). The person signs in with Google or Microsoft as usual and sees a consent page naming the tool, the company, the address they will return to, and a choice of read only or read and write. Only admins can approve. The demo company can't.
   - Anyone can register a client under any name, so the page trusts the return address, not the name. The callback addresses of Claude, ChatGPT and Cursor are listed in `KNOWN_REDIRECTS` (`app/mcp/oauth.py`), and `localhost` counts as an app on the person's own computer.
   - Any other address gets a warning: the page and the sign-in screen show the address instead of the name, read only is preselected, and the person must tick that they trust it. It is listed as `address (name)` under AI tools and in the audit log.
   - If a known tool starts showing the warning, it changed its callback address. Check the tool's own documentation, then add the address to the list.
5. `POST /oauth/token` swaps the code for an access token (1 hour) and a refresh token. Each refresh rotates both, and a connection stays alive for 90 days after its last refresh. A used refresh token does not work again. If one comes back more than a minute after it was used, it may have been copied, so the whole connection ends and the audit log records `ai_tool_revoked` with `reason: refresh_reused`. The person then connects the tool again.

Scopes are `workspace:read` and `workspace:write`. The person picks on the consent page, whatever the client asked for. A `resource` parameter, if sent, must be this server's `/mcp`.

A connection made this way is an AI tool row like a pasted token. It shows under AI tools with a "Signed in" label, can be revoked there, and ends when its owner is deactivated or stops being an admin. Connecting the same tool again replaces the earlier connection. The audit log records `ai_tool_created` with `connected_with: oauth`.

## Directory listings

- **Claude**: listed in the Connectors Directory since 29 November 2026: https://claude.ai/directory/connectors/tenant-access. Listing changes go through claude.ai/directory/manage and are reviewed again.
- **MCP Registry**: `server.json` in the repo root is our entry, named `io.github.Henvag/tenant-access`. To publish a new version, raise `version` in it, merge, then run the GitHub Action "Publish to MCP Registry" by hand. A published version can't be changed.
- **ChatGPT and Codex**: OpenAI's plugin directory, one listing for both. It needs a verified developer, domain verification at `/.well-known/openai-apps-challenge`, a privacy policy, exactly five positive and three negative test cases, a demo video, and a reviewer test account that signs in without MFA or codes. The listing text and test cases are in the plugin package Henrik uploads, not in this repository.

### The reviewer's company

Reviewers can't use the public demo, since it can't connect AI tools. Sign in with the reviewer account, register a company named exactly `Demo Company AS`, then fill it from `backend/` with `DATABASE_URL` set to the app role:

```sh
python -m app.reviewer_company reviewer@gmail.com          # dry run
python -m app.reviewer_company reviewer@gmail.com --apply
```

It adds five sample people, three apps and a week of activity. Run it again before each new review. It refuses any other company.
