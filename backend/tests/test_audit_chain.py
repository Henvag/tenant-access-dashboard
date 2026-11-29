"""The audit log is a hash chain per company: edits, gaps and reordering are found."""

import base64
import json
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from itsdangerous import TimestampSigner
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app import main
from app.auth.audit import record_admin_event
from app.auth.audit_chain import GENESIS, verify_chain
from app.auth.deletion import forget_person
from app.auth.rls import set_tenant_rls
from app.config import settings
from app.db import get_db
from app.models import AuditEvent, AuditEventType, IdentityProvider, Tenant, User, UserRole


class _Req:
    headers: dict = {}
    client = None


def _cookie(user: User) -> dict[str, str]:
    payload = {"user_id": str(user.id), "tenant_id": str(user.tenant_id), "role": user.role.value}
    data = base64.b64encode(json.dumps(payload).encode())
    return {"session": TimestampSigner(settings.session_secret).sign(data).decode()}


@pytest.fixture
async def client(app_session_factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncClient]:
    async def override_db() -> AsyncIterator[AsyncSession]:
        async with app_session_factory() as session:
            yield session

    main.app.dependency_overrides[get_db] = override_db
    async with AsyncClient(transport=ASGITransport(app=main.app), base_url="http://t") as http:
        yield http
    main.app.dependency_overrides.clear()


@pytest.fixture
async def admin_session_factory(prepared_database) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """The database owner, who can edit any row: stands in for someone tampering."""
    from tests.conftest import _admin_url

    engine = create_async_engine(_admin_url(), poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    await engine.dispose()


async def _seed(factory) -> tuple[Tenant, User, User]:
    suffix = uuid4().hex[:8]
    async with factory() as session:
        tenant = Tenant(name=f"Chain {suffix}", workspace_domain=f"chain-{suffix}.no")
        session.add(tenant)
        await session.commit()
    async with factory() as session:
        await set_tenant_rls(session, tenant.id)
        admin = User(
            tenant_id=tenant.id, email=f"admin@chain-{suffix}.no", idp=IdentityProvider.google,
            oidc_sub=f"a-{suffix}", role=UserRole.admin,
        )
        kari = User(
            tenant_id=tenant.id, email=f"kari@chain-{suffix}.no", idp=IdentityProvider.google,
            oidc_sub=f"k-{suffix}", role=UserRole.user,
        )
        session.add_all([admin, kari])
        await session.flush()
        for n in range(3):
            await record_admin_event(
                session, actor=admin, event_type=AuditEventType.domain_added, request=_Req(),
                details={"domain": f"d{n}.no", "by": kari.email},
            )
        await record_admin_event(
            session, actor=kari, event_type=AuditEventType.webhook_created, request=_Req(),
            details={"url": "https://x.no/h"},
        )
        await session.commit()
    return tenant, admin, kari


async def _check(factory, tenant) -> dict:
    async with factory() as session:
        await set_tenant_rls(session, tenant.id)
        return await verify_chain(session, tenant.id)


@pytest.mark.asyncio
async def test_chain_is_whole_and_survives_erasure(app_session_factory, client: AsyncClient) -> None:
    tenant, admin, kari = await _seed(app_session_factory)
    result = await _check(app_session_factory, tenant)
    assert result["ok"] is True and result["checked"] == 4
    assert result["head_hash"] != GENESIS

    # Deleting a person (GDPR) blanks their email in old events, and the chain still holds.
    async with app_session_factory() as session:
        await set_tenant_rls(session, tenant.id)
        await forget_person(session, await session.get(User, kari.id))
        await session.commit()
    assert (await _check(app_session_factory, tenant))["ok"] is True

    response = await client.get("/audit/verify", cookies=_cookie(admin))
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True

    exported = await client.get("/audit/export.csv", cookies=_cookie(admin))
    assert exported.text.splitlines()[0].endswith(",chain_seq,chain_hash")


@pytest.mark.asyncio
async def test_edits_and_gaps_are_found(app_session_factory, admin_session_factory) -> None:
    tenant, _admin, _kari = await _seed(app_session_factory)
    async with admin_session_factory() as session:
        await session.execute(
            text(
                "UPDATE audit_events SET details = jsonb_set(details, '{domain}', '\"evil.no\"') "
                "WHERE tenant_id = :t AND chain_seq = 2"
            ),
            {"t": tenant.id},
        )
        await session.commit()
    changed = await _check(app_session_factory, tenant)
    assert changed == {**changed, "ok": False, "broken_at": 2, "problem": "changed"}

    async with admin_session_factory() as session:
        await session.execute(
            text("DELETE FROM audit_events WHERE tenant_id = :t AND chain_seq = 2"), {"t": tenant.id}
        )
        await session.commit()
    missing = await _check(app_session_factory, tenant)
    assert missing["ok"] is False and missing["broken_at"] == 2 and missing["problem"] == "missing"


@pytest.mark.asyncio
async def test_members_cannot_verify(app_session_factory, client: AsyncClient) -> None:
    _tenant, _admin, kari = await _seed(app_session_factory)
    assert (await client.get("/audit/verify", cookies=_cookie(kari))).status_code == 403
