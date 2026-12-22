# Personal data: roles, routines and open gaps

Internal notes for running Tenant Access under GDPR (personopplysningsloven in Norway). This is a working document, not legal advice. Check it against Datatilsynet's guidance, or with a lawyer, before relying on it with customers.

The public version of what is stored and who handles it is the privacy page (`frontend/src/PrivacyPage.tsx`, served at `/privacy` and `/personvern`). Keep the two in step.

## Roles

| Data | Controller | Tenant Access is |
| --- | --- | --- |
| People, apps, audit log, webhooks, AI keys of a customer company | The customer company | Processor (databehandler) |
| Visits to tenantaccess.me (Cloudflare Web Analytics) | Teknologihjelpen | Controller |
| Billing contact and Stripe IDs | Teknologihjelpen | Controller |

Operator: Teknologihjelpen (ENK, Norway, org. no. 829 416 042). Contact for privacy questions: post@teknologihjelpen.no.

## Subprocessors

Listed on the privacy page. Today: Render (service), Neon (database), both AWS eu-central-1 in Frankfurt, Germany, since 22 December 2026; Cloudflare (DNS, proxy, analytics); Google and Microsoft (sign-in); Stripe (payments); OpenAI, Anthropic or Google only when a company adds its own AI key.

Before adding a new one: update the privacy page in both languages in the same pull request, and tell paying customers ahead of the change, as the data processing agreement requires.

### Transfers to the USA

The data is stored in Frankfurt, but these vendors are American and may handle data from the USA, for example for support.

Checked 22 December 2026. Check again once a year, and when the EU-US Data Privacy Framework (DPF) is in the news.

| Vendor | On the official DPF list | Fallback if the DPF falls | How the agreement binds us |
| --- | --- | --- | --- |
| Render | [Active](https://www.dataprivacyframework.gov/participant/9348) | EU standard contractual clauses (SCC), 2021/914 | [DPA](https://render.com/dpa) supplements the terms; entering into the terms counts as signing the SCC |
| Neon | [Active, listed under Databricks, Inc.](https://www.dataprivacyframework.gov/participant/4569), which owns Neon | SCC, 2021/914 | [Databricks DPA](https://databricks.com/dpa), part of the terms by reference ([Neon's explanation](https://neon.com/faqs/neon-contract-with-databricks)) |
| Cloudflare | [Active](https://www.dataprivacyframework.gov/participant/5666) | SCC, 2021/914 | [DPA](https://www.cloudflare.com/cloudflare-customer-dpa/) is part of the self-serve agreement |
| Stripe | [Active](https://www.dataprivacyframework.gov/participant/10014) | SCC, 2021/914 | [DPA](https://stripe.com/legal/dpa) and [transfers addendum](https://stripe.com/legal/dta) are part of the services agreement |

This was read from the vendors' public terms and the DPF list, not from inside the accounts. None of the public terms ask for a separate signature.

The DPF is valid today but contested. The EU General Court upheld it on 3 September 2025 (T-553/23, Latombe), and the appeal (C-703/25 P) was still open in November 2026 with no hearing date. If the Court of Justice strikes it down, all four agreements fall back to the SCC. Then: remove the DPF sentence from the privacy page and the DPA, and write a short transfer impact assessment for Render and Neon, which hold the database and see all of it.

## Retention

| Data | Kept |
| --- | --- |
| People, apps, grants | Until the owner deletes them, or deletes the company |
| Audit events | 12 months, on every plan. Deleted automatically, at the latest 13 months after they happened (`backend/app/auth/retention.py`). The plan only limits how far back the log shows (14/90/365 days). Deleting a person blanks their name, email and IP in their events. |
| Webhook deliveries | 30 days, cleaned daily while the server is up |
| Auth codes | Purged 10 minutes after expiry |
| Partner invites | 7 days valid; expired rows are replaced on the next invite |
| Session cookie | 12 hours after the sign-in |
| Signed-out sessions | A hash of the session id, no person or company. Useless after 12 hours, and removed at the next sign-out after that. |
| Ask and agent conversations | Not stored |
| Render logs | Render's own retention. Request logs hold method, path, status and timing, no IP or email. |

## Requests from people

A person who asks to see, correct, export or delete their data is normally the customer company's employee, so the company is the one to answer.

1. If the request comes to us, tell the person it has been passed on and forward it to the company's owner within a few days.
2. Help the owner if the dashboard can't do it: People (change role, switch off, delete), Audit (CSV export), Organization (download company data as a ZIP, delete company). The ZIP has everything stored for the company in CSV files, so one person's data can be found by filtering on their email.
3. Requests about website visits or billing are ours. Answer within one month.

## Breach routine

A breach is any event where personal data is lost, changed, exposed or made unavailable without permission: a leaked database URL or secret, a cross-tenant bug, a stolen laptop with access, a compromised GitHub, Render, Neon or Cloudflare account.

1. **Stop it.** Rotate the exposed secret, revoke sessions (change `SESSION_SECRET`), roll back the deploy, or take the service down.
2. **Write it down** as you go, in a private note: what happened, when it was found, which companies and how many people, what data, what was done. Keep this log even for small incidents; GDPR art. 33(5) requires it.
3. **Tell the affected customer companies without undue delay**, ideally within 24 hours, with what is known so far. They are the controllers and have 72 hours from when they learn of it to report to Datatilsynet.
4. **For our own data** (website visits, billing): if there is any risk to people, report to Datatilsynet within 72 hours at datatilsynet.no (Melde avvik). If the risk is high, also tell the people affected.
5. **Afterwards**, fix the cause and add a line to `docs/ops.md` if the lesson is operational.

## Open gaps

The data processing agreement is published at /dpa and /databehandleravtale (`frontend/src/DpaPage.tsx`) and has not been read by a lawyer yet. Other gaps:

- The DPA does not mention the 12 month limit on audit events or the company data download yet. Changing it takes 30 days' notice by email to every company owner (DPA 7.3). The first automatic deletion can happen at the end of November 2027, so there is time.
- Data is hosted in Frankfurt since 22 December 2026 (see the [decision log](handbook/07-decisions.md)). The old database in Oregon still holds a copy from the day of the move until it is deleted.
