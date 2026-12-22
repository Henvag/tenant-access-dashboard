"""The directory reviewer's company: filled only when it is really that company."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.audit_chain import verify_chain
from app.auth.identity import upsert_user_from_oidc
from app.auth.rls import set_tenant_rls
from app.models import IdentityProvider, OAuthClient, Tenant, User, UserRole
from app.reviewer_company import COMPANY, Refused, fill

pytestmark = pytest.mark.asyncio

Factory = async_sessionmaker[AsyncSession]


async def _register(factory: Factory, name: str) -> tuple[Tenant, str]:
    email = f"reviewer-{uuid4().hex[:8]}@gmail.com"
    async with factory() as db:
        user = await upsert_user_from_oidc(
            db,
            email=email,
            idp=IdentityProvider.google,
            oidc_sub=email,
            display_name="Reviewer",
            hosted_domain=None,
            new_tenant_name=name,
            managed_account=False,
        )
        tenant = await db.get(Tenant, user.tenant_id)
        await db.commit()
    assert tenant is not None
    return tenant, email


async def test_fills_and_resets_the_reviewer_company(app_session_factory: Factory) -> None:
    tenant, email = await _register(app_session_factory, COMPANY)
    async with app_session_factory() as db:
        assert await fill(db, email) == {"people": 5, "apps": 3, "events": 7}
        await db.commit()

    # A reviewer deactivates Erik; the next run puts him back and adds no duplicates.
    async with app_session_factory() as db:
        await set_tenant_rls(db, tenant.id)
        erik = await db.scalar(select(User).where(User.display_name == "Erik Testesen"))
        assert erik is not None
        erik.disabled_at = datetime.now(UTC)
        await db.commit()
    async with app_session_factory() as db:
        assert await fill(db, email) == {"people": 0, "apps": 0, "events": 7}
        await db.commit()

    async with app_session_factory() as db:
        await set_tenant_rls(db, tenant.id)
        erik = await db.scalar(select(User).where(User.display_name == "Erik Testesen"))
        assert erik is not None and erik.disabled_at is None
        assert await db.scalar(select(func.count()).select_from(OAuthClient)) == 3
        chain = await verify_chain(db, tenant.id)
        assert chain["ok"] and chain["unsealed"] == 0


async def test_refuses_any_other_company(app_session_factory: Factory) -> None:
    _, other = await _register(app_session_factory, "Real Customer AS")
    async with app_session_factory() as db:
        with pytest.raises(Refused):
            await fill(db, other)
        with pytest.raises(Refused):
            await fill(db, "nobody@gmail.com")

    # Right name, but with a person the script didn't add.
    tenant, email = await _register(app_session_factory, COMPANY)
    async with app_session_factory() as db:
        await set_tenant_rls(db, tenant.id)
        db.add(
            User(
                tenant_id=tenant.id,
                email="someone@real.example",
                idp=IdentityProvider.google,
                oidc_sub=uuid4().hex,
                role=UserRole.user,
            )
        )
        await db.commit()
    async with app_session_factory() as db:
        with pytest.raises(Refused):
            await fill(db, email)
