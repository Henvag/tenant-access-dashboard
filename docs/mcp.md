# MCP server for AI tools

Tenant Access has an MCP server at `https://tenantaccess.me/mcp`. An admin can connect Claude Code, Codex or another MCP client to their company and ask things like "who hasn't signed in this month?" or "deactivate Ola everywhere".

## Tokens

An admin makes a token under **AI tools** in the dashboard. Each token has:

- a name, such as "Claude Code on my laptop"
- access: **read only** (people, apps, audit log) or **read and write** (can also deactivate people)
- an expiry of 30, 90 or 365 days

The token acts as the admin who made it, in that company only. It stops working when it expires, when any admin revokes it, or when its owner is deactivated (their tokens are revoked as part of offboarding) or stops being an admin. Only a SHA-256 hash is stored. A company can have up to 10 active tokens.

A token looks like `ta_<tenant id>_<secret>`. The tenant part is not secret: the server uses it to scope row-level security to that tenant before it looks up the token's hash, so a token can never read another company's rows.

## Tools

| Tool | Access | What it does |
| --- | --- | --- |
| `list_people` | read | Email, name, role, active or deactivated, last sign-in. Optional `search` and `status`. |
| `list_apps` | read | Apps that sign in through Tenant Access, who may open them, on or off. |
| `read_audit_log` | read | Recent audit events within the plan's retention. Optional `limit`, `since`, `event_type`, `email`. |
| `deactivate_user` | read and write | Same as switching a person off in People: blocks sign-in, ends app sessions where supported, deactivates connected app accounts, revokes their AI tool tokens. |

Times are Norwegian time (Europe/Oslo), as ISO 8601 with the offset.

## Audit

- `ai_tool_created` and `ai_tool_revoked` when a token is made or revoked.
- `ai_tool_used` for each read tool call, with the tool and token name.
- `deactivate_user` writes the normal `user_disabled` event, with the token name under `via`.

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

## Not yet

- OAuth sign-in (protected resource metadata and client registration), so the server can be added as a connector in claude.ai on the web without pasting a token.
