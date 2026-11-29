# 10. Glossary

| Word | Meaning here |
| --- | --- |
| **Tenant / company** | One customer company. In code and the database it is a `tenant`; in the UI it is a company. |
| **Owner** | The first verified person on a company's domain. Can do everything, including billing and deleting. |
| **Outside admin / partner** | An admin from another company (usually an IT firm) invited into a company. |
| **Workspace** | Same as company. A Gmail or Outlook address gets a private workspace of its own. |
| **RLS (row-level security)** | Postgres feature that hides rows that belong to another company, set per transaction with `app.tenant_id`. |
| **BYPASSRLS** | A Postgres role setting that skips RLS. The app's role must never have it. |
| **IdP (identity provider)** | Who proves who someone is. Google and Microsoft are IdPs for us; we are the IdP for Grafana, Outline, Slack. |
| **Relying party / service provider / app** | An app that signs people in through Tenant Access. "Relying party" is the OIDC word, "service provider" the SAML word. |
| **OIDC (OpenID Connect)** | Sign-in standard used by self-hosted tools and by Google/Microsoft. |
| **SAML** | Older sign-in standard that cloud apps like Slack require. |
| **SCIM / provisioning** | Creating, updating and deactivating someone's account inside an app automatically. |
| **Offboarding** | Removing a person's access when they leave. "Deactivate everywhere" in Tenant Access. |
| **Sign-out connector** | An admin credential saved for an app so Tenant Access can end sessions or suspend the account there. |
| **Back-channel logout** | An OIDC message we send to an app to say a person is signed out. |
| **Audit log / hash chain** | The list of events per company. Each event includes a hash of the one before, so edits show up. |
| **nOAuth** | An attack where an unverified Microsoft email is used to take over an account. Blocked with `xms_edov`. |
| **PKCE** | Extra check in the OIDC code flow that stops a stolen code being used. |
| **MCP (Model Context Protocol)** | Standard that lets AI assistants (Claude, ChatGPT, Codex) call tools. Ours is at `/mcp`. |
| **DCR (dynamic client registration)** | MCP clients register themselves with our OAuth server instead of an admin making a client. |
| **AI tools / AI tool token** | The admin tab and tokens for connecting MCP clients. Token format `ta_...`. |
| **Ask** | The question box in the dashboard, answered by a model on Cloudflare Workers AI. |
| **Neurons** | Cloudflare's unit for Workers AI usage. 10,000 a day free. |
| **Edge Worker / edge copy** | The Cloudflare Worker that serves stored copies of the public pages. Header `X-Edge-Copy: hit`. |
| **Preflight** | `app/preflight.py`, the start-up check that decides whether to migrate. |
| **Migration** | A numbered file in `backend/alembic/versions/` that changes the database schema. |
| **Demo company** | Nordlys Analytics on `nordlys.example`, read-only, behind "Explore the live demo". |
| **Cold start** | The 30 to 60 seconds Render's free plan needs to wake up. |
| **DPA / databehandleravtale** | Data processing agreement between us and a customer company. |
| **ENK** | Enkeltpersonforetak, a Norwegian sole proprietorship. Teknologihjelpen is one. |
| **MSP / IT firm** | A company that runs IT for other companies. A main target group. |
