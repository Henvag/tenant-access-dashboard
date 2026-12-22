"""Old audit events are deleted on schedule, and the hash chain still checks out."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.auth import retention
from app.auth.audit_chain import seal, verify_chain
from app.auth.retention import KEEP, SLACK, prune_audit_events, run_once
from app.auth.rls import set_tenant_rls
from app.billing.plans import PLANS
from app.models import (
    AuditEvent,
    AuditEventType,
    IdentityProvider,
    Tenant,
    WebhookDelivery,
    WebhookEndpoint,
)

pytestmark = pytest.mark.asyncio

NOW = datetime(2028, 6, 1, 12, tzinfo=UTC)


@pytest.fixture
async def admin_session_factory(prepared_database) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """The database owner, who can edit any row: stands in for someone tampering."""
    from tests.conftest import _admin_url

    engine = create_async_engine(_admin_url(), poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    await engine.dispose()


async def _company(factory, *days_ago: float) -> Tenant:
    """A company with one sealed event per entry, that many days before NOW."""
    suffix = uuid4().hex[:8]
    async with factory() as session:
        tenant = Tenant(name=f"Keep {suffix}", workspace_domain=f"keep-{suffix}.no")
        session.add(tenant)
        await session.commit()
    await _add(factory, tenant, *days_ago)
    return tenant


async def _add(factory, tenant: Tenant, *days_ago: float) -> None:
    async with factory() as session:
        await set_tenant_rls(session, tenant.id)
        for days in days_ago:
            event = AuditEvent(
                tenant_id=tenant.id,
                email="ola@keep.no",
                event_type=AuditEventType.login,
                idp=IdentityProvider.google,
                created_at=NOW - timedelta(days=days),
            )
            await seal(session, event)
            session.add(event)
            await session.flush()
        await session.commit()


async def _prune(factory, tenant: Tenant, now: datetime = NOW) -> int:
    async with factory() as session:
        await set_tenant_rls(session, tenant.id)
        removed = await prune_audit_events(session, tenant.id, now=now)
        await session.commit()
        return removed


async def _check(factory, tenant: Tenant) -> dict:
    async with factory() as session:
        await set_tenant_rls(session, tenant.id)
        return await verify_chain(session, tenant.id)


async def _events(factory, tenant: Tenant) -> list[AuditEvent]:
    async with factory() as session:
        await set_tenant_rls(session, tenant.id)
        return list(
            await session.scalars(
                select(AuditEvent)
                .where(AuditEvent.tenant_id == tenant.id)
                .order_by(AuditEvent.chain_seq)
            )
        )


async def test_no_plan_loses_events_it_still_shows():
    assert KEEP >= timedelta(days=max(p.audit_retention_days for p in PLANS.values()))


async def test_old_events_go_and_the_chain_still_holds(app_session_factory):
    tenant = await _company(app_session_factory, 500, 420, 366, 364, 10)
    before = await _check(app_session_factory, tenant)

    assert await _prune(app_session_factory, tenant) == 3

    events = await _events(app_session_factory, tenant)
    assert [e.chain_seq for e in events] == [4, 5, 6]
    record = events[-1]
    assert record.event_type == AuditEventType.audit_pruned
    assert record.email == "" and record.ip_address is None
    assert record.details["events"] == 3
    assert record.details["through_seq"] == 3
    assert record.details["chain_ok"] is True

    after = await _check(app_session_factory, tenant)
    assert after == {
        **after, "ok": True, "checked": 3, "head_seq": 6, "pruned_through": 3, "broken_at": None,
    }
    # A seal noted before the deletion is still there at the same number.
    assert before["head_seq"] == 5 and events[1].chain_hash == before["head_hash"]


async def test_waits_until_the_oldest_event_is_a_month_past_the_limit(app_session_factory):
    days = (KEEP + SLACK).days
    tenant = await _company(app_session_factory, days - 1, 1)
    assert await _prune(app_session_factory, tenant) == 0
    assert len(await _events(app_session_factory, tenant)) == 2
    assert await _prune(app_session_factory, tenant, NOW + timedelta(days=2)) == 1


async def test_cleaning_again_later_and_a_company_gone_quiet(app_session_factory):
    tenant = await _company(app_session_factory, 420, 200, 100)
    assert await _prune(app_session_factory, tenant) == 1
    # A year and a half on, everything has expired, the first cleaning's record too
    # (written today by the real clock, so before the later "now").
    later = NOW + timedelta(days=600)
    removed = await _prune(app_session_factory, tenant, later)
    assert removed == 3
    events = await _events(app_session_factory, tenant)
    assert [(e.chain_seq, e.event_type) for e in events] == [(5, AuditEventType.audit_pruned)]
    check = await _check(app_session_factory, tenant)
    assert check["ok"] is True and check["pruned_through"] == 4 and check["head_seq"] == 5

    # New events carry on from the same chain.
    await _add(app_session_factory, tenant, 0)
    check = await _check(app_session_factory, tenant)
    assert check["ok"] is True and check["head_seq"] == 6


async def test_deleting_events_by_hand_is_still_found(app_session_factory, admin_session_factory):
    async def delete_through(tenant: Tenant, seq: int) -> None:
        async with admin_session_factory() as session:
            await session.execute(
                text("DELETE FROM audit_events WHERE tenant_id = :t AND chain_seq <= :s"),
                {"t": tenant.id, "s": seq},
            )
            await session.commit()

    # The start of the log removed without a record.
    tenant = await _company(app_session_factory, 30, 20, 10)
    await delete_through(tenant, 1)
    check = await _check(app_session_factory, tenant)
    assert check["ok"] is False and check["broken_at"] == 1 and check["problem"] == "missing"

    # More removed than the scheduled deletion recorded.
    tenant = await _company(app_session_factory, 420, 30, 20, 10)
    assert await _prune(app_session_factory, tenant) == 1
    await delete_through(tenant, 2)
    check = await _check(app_session_factory, tenant)
    assert check["ok"] is False and check["broken_at"] == 2 and check["problem"] == "missing"


async def test_tampering_in_the_deleted_part_is_written_down(
    app_session_factory, admin_session_factory
):
    tenant = await _company(app_session_factory, 420, 410, 10)
    async with admin_session_factory() as session:
        await session.execute(
            text("UPDATE audit_events SET error_code = 'x' WHERE tenant_id = :t AND chain_seq = 1"),
            {"t": tenant.id},
        )
        await session.commit()
    assert await _prune(app_session_factory, tenant) == 2
    assert (await _events(app_session_factory, tenant))[-1].details["chain_ok"] is False


async def test_run_once_cleans_each_company_and_old_deliveries(app_session_factory):
    old = await _company(app_session_factory, 420, 5)
    recent = await _company(app_session_factory, 300, 5)
    async with app_session_factory() as session:
        await set_tenant_rls(session, recent.id)
        endpoint = WebhookEndpoint(
            tenant_id=recent.id, url="https://x.no/h", secret_encrypted="x", secret_hint="x"
        )
        session.add(endpoint)
        await session.flush()
        for days, status in ((31, "succeeded"), (31, "pending"), (29, "failed")):
            session.add(
                WebhookDelivery(
                    tenant_id=recent.id, endpoint_id=endpoint.id, event_type="login",
                    payload={}, status=status, created_at=NOW - timedelta(days=days),
                )
            )
        await session.commit()

    await run_once(app_session_factory, now=NOW)

    assert (await _events(app_session_factory, old))[0].chain_seq == 2
    assert len(await _events(app_session_factory, recent)) == 2
    async with app_session_factory() as session:
        await set_tenant_rls(session, recent.id)
        left = await session.scalar(
            select(func.count())
            .select_from(WebhookDelivery)
            .where(WebhookDelivery.tenant_id == recent.id)
        )
    assert left == 2


async def test_one_company_failing_does_not_stop_the_rest(app_session_factory, monkeypatch):
    broken = await _company(app_session_factory, 420, 5)
    fine = await _company(app_session_factory, 420, 5)
    real = retention.prune_audit_events

    async def flaky(session, tenant_id, *, now=None):
        if tenant_id == broken.id:
            raise RuntimeError("boom")
        return await real(session, tenant_id, now=now)

    monkeypatch.setattr(retention, "prune_audit_events", flaky)
    await run_once(app_session_factory, now=NOW)
    assert len(await _events(app_session_factory, broken)) == 2
    assert (await _events(app_session_factory, fine))[0].chain_seq == 2
