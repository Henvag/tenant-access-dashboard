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

## Scheduled deletion of old events

Events are deleted after 12 months (`backend/app/auth/retention.py`), for GDPR's sake. That
must not look like tampering, and tampering must not look like that:

- Only the start of the chain is ever deleted, never something in the middle.
- Each deletion adds an `audit_pruned` event to the chain. Its details hold the number and hash
  of the last event deleted (`through_seq`, `through_hash`), how many went, and `chain_ok`.
- The check starts from there: the first event left must have the next number and link to that
  hash. The Audit page then says up to which number events were deleted.
- If the start is missing without such an event, or more is missing than it says, that is still
  reported as missing events.
- The part about to be deleted is checked first. If it had been tampered with, `chain_ok` is
  false and the event shows in red, since the evidence itself is gone after that.
- A seal noted earlier is still found at its number as long as that event is under 12 months old.

## What it proves

Someone who can rewrite the whole table could also rebuild the chain. The chain is evidence
against that only for someone who kept an earlier seal: note the latest seal from the Audit page,
or keep the CSV exports, and a later check must still contain that hash at that number.
