# Tamper-evident audit log

Each company's audit events form a hash chain (`backend/app/auth/audit_chain.py`).

- Every new event gets the next number in its company (`chain_seq`) and
  `chain_hash = sha256(previous chain_hash | event content)`. The first event links to 64 zeros.
- Writes take a per-company advisory lock, so numbers never collide.
- **Check for changes** on the Audit page (`GET /audit/verify`, admins) walks the whole chain and
  reports the first event that was changed or is missing, plus the latest seal (number and hash).
- The CSV export has `chain_seq` and `chain_hash` columns.

## What is covered

Covered: number, company, time, event type, sign-in provider, error code, and details.
Not covered: email, IP address, browser, person id, and the detail keys `by`, `email`, `target`,
`owner`. Those can be erased when a person is deleted (GDPR), and erasure must not break the chain.

The demo company is not chained: its seeded events are moved and pruned on purpose.
Events written before migration 031, or by an old instance during a deploy, are backfilled or
reported as "not covered"; they do not count as a break.

## What it proves

Someone who can rewrite the whole table could also rebuild the chain. The chain is evidence
against that only for someone who kept an earlier seal: note the latest seal from the Audit page,
or keep the CSV exports, and a later check must still contain that hash at that number.
