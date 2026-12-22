# Tenant Access handbook

This is the single place to look things up about Tenant Access: what it is, how it is
built and run, what to do when something breaks, and why things are the way they are.
It is plain Markdown in the repository, so it works without any AI tool, it is
versioned with the code, and anyone with the repo can read it.

## Pages

| Page | Read it when |
| --- | --- |
| [1. Product](01-product.md) | You are new, or need to explain what Tenant Access does |
| [2. Architecture](02-architecture.md) | You need to know which part does what, and where the code is |
| [3. Run, deploy and roll back](03-run-deploy-rollback.md) | You want to run it locally, ship a change, or undo one |
| [4. Runbooks](04-runbooks.md) | Something is broken right now |
| [5. Security](05-security.md) | You are changing anything near sign-in, data or secrets |
| [6. Integrations](06-integrations.md) | You are connecting an app, or one stopped working |
| [7. Decision log](07-decisions.md) | You wonder why something was done a certain way |
| [8. Accounts and services](08-accounts-and-services.md) | You need to know which outside service does what |
| [9. Business](09-business.md) | You need the company, pricing and listing facts |
| [10. Glossary](10-glossary.md) | A word in here means nothing to you |

## Other docs

The handbook links to these instead of copying them. They hold the detail.

- [README](../../README.md): product tour, how sign-in and RLS work, local setup
- [ops.md](../ops.md): how it runs in production, database roles, migrations, Ask
- [cloudflare.md](../cloudflare.md): domain, DNS, proxy and rate limits
- [cloudflare/edge/README.md](../../cloudflare/edge/README.md): the edge Worker
- [billing.md](../billing.md): Stripe and Vipps
- [gdpr.md](../gdpr.md): personal data, retention, breach routine
- [mcp.md](../mcp.md): connecting Claude, Codex and other MCP clients
- [audit-chain.md](../audit-chain.md): how the audit log is sealed
- [security-test-2026-12.md](../security-test-2026-12.md): last security test, and [the one before](../security-test-2026-11.md)

## Rules for this handbook

- **Never write a secret here.** No passwords, API keys, tokens or connection strings.
  Name the setting (for example `DATABASE_URL`) and where it lives (Render). The repo is
  public.
- **Update it in the same pull request** as the change it describes. A new environment
  variable, a new outside service or a new decision goes in here before merge.
- **Date decisions and incidents** with the full date (2026-11-29), not "yesterday".
- **Keep it short and plain.** Link to code and the other docs for detail.
- If something here turns out to be wrong, fix it or delete it. A wrong page is worse
  than a missing one.

Last full review: 2026-11-29.
