"""Scheduled deletion of old audit events (GDPR storage limitation).

Every company's audit events are kept for ``KEEP`` (12 months, the longest any plan
shows), whatever its plan. A shorter plan only hides older events, so upgrading shows
them again and a lapsed subscription never destroys history. A company's log is cleaned
once its oldest event is ``SLACK`` past that, so no event lives longer than about 13
months and a busy company gets one cleaning a month, not one a day.

Deletion always takes the start of the hash chain, never a gap in it, and leaves an
``audit_pruned`` event that lets ``verify_chain`` carry on from the first event kept.
If the part being deleted had been tampered with, that event says so, because the
evidence goes with it.

The demo company is left alone; it prunes itself (app/demo.py).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.audit import record_audit_pruned
from app.auth.audit_chain import lock_chain, verify_chain
from app.auth.rls import set_tenant_rls
from app.billing.plans import PLANS
from app.demo import DEMO_TENANT_ID
from app.models import AuditEvent, Tenant, WebhookDelivery
from app.webhooks.service import KEEP_DELIVERIES

log = logging.getLogger(__name__)

KEEP = timedelta(days=max(plan.audit_retention_days for plan in PLANS.values()))
SLACK = timedelta(days=25)

# After start-up, which has already woken the database, then once a day. A daily check
# does not keep Neon awake (see app/background.py).
START_DELAY_SECONDS = 60.0
INTERVAL_SECONDS = 24 * 60 * 60.0


async def prune_audit_events(
    session: AsyncSession, tenant_id: UUID, *, now: datetime | None = None
) -> int:
    """Delete one company's expired audit events. Returns how many.

    RLS must already be set for the company. The caller commits.
    """
    if tenant_id == DEMO_TENANT_ID:
        return 0
    now = now or datetime.now(UTC)
    cutoff = now - KEEP
    mine = AuditEvent.tenant_id == tenant_id

    oldest = await session.scalar(select(func.min(AuditEvent.created_at)).where(mine))
    if oldest is None or oldest >= cutoff - SLACK:
        return 0

    # Same lock as every audit write, so the chain can't grow or be cleaned meanwhile.
    await lock_chain(session, tenant_id)
    first_kept = await session.scalar(
        select(func.min(AuditEvent.chain_seq)).where(mine, AuditEvent.created_at >= cutoff)
    )
    expired = [mine, AuditEvent.chain_seq.is_not(None)]
    if first_kept is not None:
        expired.append(AuditEvent.chain_seq < first_kept)
    last = (
        await session.execute(
            select(AuditEvent.chain_seq, AuditEvent.chain_hash)
            .where(*expired)
            .order_by(AuditEvent.chain_seq.desc())
            .limit(1)
        )
    ).first()
    # Events outside the chain (see verify_chain) have no number, so they go by age alone.
    loose = [mine, AuditEvent.chain_seq.is_(None), AuditEvent.created_at < cutoff]
    removed = (await session.execute(delete(AuditEvent).where(*loose))).rowcount
    if last is None:
        return removed

    check = await verify_chain(session, tenant_id, through=last.chain_seq)
    count = await session.scalar(select(func.count()).select_from(AuditEvent).where(*expired))
    # Written before the deletion: it takes the next number after the current last event,
    # which may itself be about to go.
    await record_audit_pruned(
        session,
        tenant_id=tenant_id,
        details={
            "events": count + removed,
            "before": cutoff.isoformat(timespec="seconds"),
            "through_seq": last.chain_seq,
            "through_hash": last.chain_hash,
            "chain_ok": check["ok"],
        },
    )
    if not check["ok"]:
        log.warning(
            "company %s: audit chain was already broken at event %s, now deleted on schedule",
            tenant_id,
            check["broken_at"],
        )
    await session.execute(
        delete(AuditEvent).where(mine, AuditEvent.chain_seq <= last.chain_seq)
    )
    return count + removed


async def prune_webhook_deliveries(
    session: AsyncSession, tenant_id: UUID, *, now: datetime | None = None
) -> int:
    """Delete deliveries past their 30 days, also for a company with no new events."""
    result = await session.execute(
        delete(WebhookDelivery).where(
            WebhookDelivery.tenant_id == tenant_id,
            WebhookDelivery.created_at < (now or datetime.now(UTC)) - KEEP_DELIVERIES,
            WebhookDelivery.status != "pending",
        )
    )
    return result.rowcount


async def run_once(
    factory: async_sessionmaker[AsyncSession], *, now: datetime | None = None
) -> int:
    """Clean every company, each in its own transaction. Returns audit events deleted."""
    async with factory() as session:
        tenant_ids = list(await session.scalars(select(Tenant.id)))
    total = 0
    for tenant_id in tenant_ids:
        try:
            async with factory() as session:
                await set_tenant_rls(session, tenant_id)
                events = await prune_audit_events(session, tenant_id, now=now)
                await prune_webhook_deliveries(session, tenant_id, now=now)
                await session.commit()
        except Exception:  # one company's trouble must not stop the others
            log.exception("retention failed for company %s", tenant_id)
            continue
        if events:
            log.info("company %s: deleted %s expired audit events", tenant_id, events)
        total += events
    return total


async def run_forever(factory: async_sessionmaker[AsyncSession]) -> None:
    delay = START_DELAY_SECONDS
    while True:
        await asyncio.sleep(delay)
        try:
            await run_once(factory)
        except Exception:
            log.exception("retention run failed")
        delay = INTERVAL_SECONDS
