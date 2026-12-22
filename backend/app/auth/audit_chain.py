"""Tamper-evident audit log: each company's events form a hash chain.

Every new event gets the next number in its company (``chain_seq``) and
``chain_hash = sha256(previous chain_hash | this event's content)``. Removing,
reordering or editing an event breaks every hash after it, which
``verify_chain`` finds.

What the chain covers: the event's number, company, time, type, sign-in
provider, error code, and its details. It leaves out what GDPR erasure may
remove later (email, IP address, browser, person id, and email-holding detail
keys), so deleting a person never breaks the chain. The demo company is not
chained, since its seeded events are moved and pruned.

The chain proves edits after the fact only to someone who kept an earlier head
hash: anyone who can rewrite the table could rebuild it. So the dashboard shows
the current head for admins to note, and it goes out with the CSV export.

Old events are deleted on schedule from the start of the chain
(``app/auth/retention.py``). Each deletion adds an ``audit_pruned`` event, itself
part of the chain, holding the number and hash of the last event it removed.
``verify_chain`` picks up from there. A missing start without a matching
``audit_pruned`` event is still a break.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditEvent, AuditEventType

GENESIS = "0" * 64
# Detail keys that hold a person's email and may be blanked on erasure.
PERSONAL_DETAIL_KEYS = frozenset({"by", "email", "target", "owner"})


def _utc(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def content(
    *,
    tenant_id: UUID | str,
    seq: int,
    created_at: datetime,
    event_type: str,
    idp: str | None,
    error_code: str | None,
    details: dict | None,
) -> str:
    kept = (
        {k: v for k, v in details.items() if k not in PERSONAL_DETAIL_KEYS}
        if isinstance(details, dict)
        else details
    )
    return json.dumps(
        {
            "tenant": str(tenant_id),
            "seq": seq,
            "at": _utc(created_at),
            "type": event_type,
            "idp": idp,
            "error": error_code,
            "details": kept,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )


def link(previous: str, body: str) -> str:
    return hashlib.sha256(f"{previous}|{body}".encode()).hexdigest()


def _value(enum_or_str) -> str | None:
    if enum_or_str is None:
        return None
    return getattr(enum_or_str, "value", enum_or_str)


def event_content(event: AuditEvent, seq: int) -> str:
    return content(
        tenant_id=event.tenant_id,
        seq=seq,
        created_at=event.created_at,
        event_type=_value(event.event_type),
        idp=_value(event.idp),
        error_code=event.error_code,
        details=event.details,
    )


async def lock_chain(session: AsyncSession, tenant_id) -> None:
    """One writer per company at a time until commit, so numbers never collide."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"audit_chain:{tenant_id}"},
    )


async def seal(session: AsyncSession, event: AuditEvent) -> None:
    """Give ``event`` its place in the company's chain. Call before the insert."""
    if event.created_at is None:
        event.created_at = datetime.now(UTC)
    await lock_chain(session, event.tenant_id)
    last = (
        await session.execute(
            select(AuditEvent.chain_seq, AuditEvent.chain_hash)
            .where(AuditEvent.tenant_id == event.tenant_id, AuditEvent.chain_seq.is_not(None))
            .order_by(AuditEvent.chain_seq.desc())
            .limit(1)
        )
    ).first()
    seq = (last[0] + 1) if last else 1
    previous = last[1] if last else GENESIS
    event.chain_seq = seq
    event.chain_hash = link(previous, event_content(event, seq))


async def head(session: AsyncSession, tenant_id) -> tuple[int, str] | None:
    row = (
        await session.execute(
            select(AuditEvent.chain_seq, AuditEvent.chain_hash)
            .where(AuditEvent.tenant_id == tenant_id, AuditEvent.chain_seq.is_not(None))
            .order_by(AuditEvent.chain_seq.desc())
            .limit(1)
        )
    ).first()
    return (row[0], row[1]) if row else None


async def _start(session: AsyncSession, tenant_id) -> tuple[int, str]:
    """Number and hash of the last event deleted on schedule, or (0, GENESIS).

    Only trusted when the chain really starts later than that number; the walk then
    proves the first kept event links to this hash.
    """
    first = await session.scalar(
        select(func.min(AuditEvent.chain_seq)).where(AuditEvent.tenant_id == tenant_id)
    )
    if first is None or first == 1:
        return 0, GENESIS
    details = await session.scalar(
        select(AuditEvent.details)
        .where(
            AuditEvent.tenant_id == tenant_id,
            AuditEvent.event_type == AuditEventType.audit_pruned,
            AuditEvent.chain_seq.is_not(None),
        )
        .order_by(AuditEvent.chain_seq.desc())
        .limit(1)
    )
    through = (details or {}).get("through_seq")
    through_hash = (details or {}).get("through_hash")
    if isinstance(through, int) and isinstance(through_hash, str) and through < first:
        return through, through_hash
    return 0, GENESIS


async def verify_chain(
    session: AsyncSession, tenant_id, batch: int = 2000, through: int | None = None
) -> dict:
    """Walk the chain, or its part up to number ``through``.

    Returns how many events were checked and the first break.
    """
    pruned, previous = await _start(session, tenant_id)
    expected = pruned + 1
    checked = 0
    unsealed = await session.scalar(
        select(func.count())
        .select_from(AuditEvent)
        .where(AuditEvent.tenant_id == tenant_id, AuditEvent.chain_seq.is_(None))
    )
    after = 0
    upto = [] if through is None else [AuditEvent.chain_seq <= through]
    while True:
        rows = (
            await session.scalars(
                select(AuditEvent)
                .where(AuditEvent.tenant_id == tenant_id, AuditEvent.chain_seq > after, *upto)
                .order_by(AuditEvent.chain_seq)
                .limit(batch)
            )
        ).all()
        if not rows:
            break
        for row in rows:
            if row.chain_seq != expected:
                return _result(False, checked, pruned, previous, expected, "missing", unsealed)
            if link(previous, event_content(row, row.chain_seq)) != row.chain_hash:
                return _result(False, checked, pruned, previous, expected, "changed", unsealed)
            previous = row.chain_hash
            expected += 1
            checked += 1
        after = rows[-1].chain_seq
    # Events outside the chain (written while a deploy switched over, or by hand) are
    # reported, not treated as a break: the chain itself is whole.
    return _result(True, checked, pruned, previous, None, None, unsealed)


def _result(ok, checked, pruned, previous, broken_at, problem, unsealed) -> dict:
    return {
        "ok": ok,
        "checked": checked,
        "head_seq": pruned + checked,
        # Events up to this number were deleted on schedule (0: none yet).
        "pruned_through": pruned,
        "head_hash": previous if checked else None,
        "broken_at": broken_at,
        "problem": problem,
        "unsealed": unsealed or 0,
    }
