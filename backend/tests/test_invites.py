"""Company invite links and pending app grants by email."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import main
from app.api.invites import INVITE_LINK_TTL
from app.auth.identity import upsert_user_from_oidc
from app.auth.rls import set_tenant_rls
from app.config import settings
from app.db import get_db
from app.models import (
    AppGrant,
    CompanyInviteToken,
    IdentityProvider,
    PendingAppGrant,
    Tenant,
    User,
    UserRole,
)
from app.oauth import keys

pytestmark = pytest.mark.asyncio


def _session_cookie(user: User) -> str:
    import base64
    import json

    from itsdangerous import TimestampSigner

    payload = {
        "user_id": str(user.id),
        "tenant_id": str(user.tenant_id),
        "role": user.role.value,
    }
    data = base64.b64encode(json.dumps(payload).encode())
    return TimestampSigner(settings.session_secret).sign(data).decode()


async def _seed(
    factory: async_sessionmaker[AsyncSession],
) -> tuple[Tenant, User]:
    suffix = uuid4().hex[:8]
    domain = f"invite-{suffix}.com"
    async with factory() as session:
        tenant = Tenant(name=f"Invite Co {suffix}", workspace_domain=domain)
        session.add(tenant)
        await session.commit()
        await session.refresh(tenant)

    async with factory() as session:
        await set_tenant_rls(session, tenant.id)
        admin = User(
            tenant_id=tenant.id,
            email=f"admin@{domain}",
            idp=IdentityProvider.google,
            oidc_sub=f"admin-{suffix}",
            role=UserRole.admin,
            display_name="Ada Admin",
        )
        session.add(admin)
        await session.flush()
        t = await session.scalar(select(Tenant).where(Tenant.id == tenant.id))
        assert t is not None
        t.owner_user_id = admin.id
        # Refresh while app.tenant_id is still set; RLS hides the row after commit.
        await session.refresh(admin)
        await session.commit()
    return tenant, admin


@pytest.fixture
async def client(
    app_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncClient]:
    async def override_db() -> AsyncIterator[AsyncSession]:
        async with app_session_factory() as session:
            yield session

    main.app.dependency_overrides[get_db] = override_db
    keys.reset_cache()
    transport = ASGITransport(app=main.app)
    async with AsyncClient(
        transport=transport, base_url="http://testserver", follow_redirects=False
    ) as http:
        yield http
    main.app.dependency_overrides.clear()


async def test_company_invite_create_lookup_rotate(
    client: AsyncClient, app_session_factory: async_sessionmaker[AsyncSession]
):
    tenant, admin = await _seed(app_session_factory)
    cookie = {"session": _session_cookie(admin)}

    empty = await client.get("/invites/company", cookies=cookie)
    assert empty.status_code == 200 and empty.json() is None

    created = await client.post("/invites/company", cookies=cookie)
    assert created.status_code == 200
    body = created.json()
    assert body["token"]
    assert f"invite={body['token']}" in body["url"]

    again = await client.post("/invites/company", cookies=cookie)
    assert again.json()["token"] == body["token"]

    public = await client.get(f"/public/invites/{body['token']}")
    assert public.status_code == 200
    assert public.json() == {
        "tenant_name": tenant.name,
        "workspace_domain": tenant.workspace_domain,
        "has_logo": False,
    }

    rotated = await client.post("/invites/company/rotate", cookies=cookie)
    assert rotated.status_code == 200
    assert rotated.json()["token"] != body["token"]
    gone = await client.get(f"/public/invites/{body['token']}")
    assert gone.status_code == 404


async def test_company_invite_expires(
    client: AsyncClient, app_session_factory: async_sessionmaker[AsyncSession]
):
    tenant, admin = await _seed(app_session_factory)
    cookie = {"session": _session_cookie(admin)}
    first = (await client.post("/invites/company", cookies=cookie)).json()
    lifetime = datetime.fromisoformat(first["expires_at"]) - datetime.fromisoformat(
        first["created_at"]
    )
    assert lifetime == INVITE_LINK_TTL

    async def age(by: timedelta) -> None:
        async with app_session_factory() as session:
            await session.execute(
                update(CompanyInviteToken)
                .where(CompanyInviteToken.tenant_id == tenant.id)
                .values(created_at=datetime.now(UTC) - by)
            )
            await session.commit()

    await age(INVITE_LINK_TTL - timedelta(minutes=5))
    assert (await client.get(f"/public/invites/{first['token']}")).status_code == 200

    await age(INVITE_LINK_TTL + timedelta(seconds=1))
    assert (await client.get(f"/public/invites/{first['token']}")).status_code == 404
    assert (await client.get(f"/public/invites/{first['token']}/logo")).status_code == 404
    assert (await client.get("/invites/company", cookies=cookie)).json() is None

    # Copying the link again makes a new one; the old token stays dead.
    second = (await client.post("/invites/company", cookies=cookie)).json()
    assert second["token"] != first["token"]
    assert (await client.get(f"/public/invites/{second['token']}")).status_code == 200
    assert (await client.get(f"/public/invites/{first['token']}")).status_code == 404


async def test_logo_is_cleaned_when_stored_and_when_served(
    client: AsyncClient, app_session_factory: async_sessionmaker[AsyncSession]
):
    tenant, admin = await _seed(app_session_factory)
    cookie = {"session": _session_cookie(admin)}
    hostile = (
        b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)">'
        b'<script>alert(1)</script><path d="M0 0h1"/></svg>'
    )
    # The browser's claim that it is a PNG doesn't matter.
    stored = await client.put(
        "/company/logo", files={"file": ("logo.png", hostile, "image/png")}, cookies=cookie
    )
    assert stored.status_code == 204
    served = await client.get("/company/logo", cookies=cookie)
    assert served.headers["content-type"] == "image/svg+xml"
    assert b"alert" not in served.content and b"M0 0h1" in served.content

    # A logo stored before the rules existed is cleaned on the way out.
    async with app_session_factory() as session:
        await session.execute(
            update(Tenant).where(Tenant.id == tenant.id).values(logo_bytes=hostile)
        )
        await session.commit()
    token = (await client.post("/invites/company", cookies=cookie)).json()["token"]
    for path in ("/company/logo", f"/public/invites/{token}/logo"):
        old = await client.get(path, cookies=cookie)
        assert old.status_code == 200 and b"alert" not in old.content
        assert "sandbox" in old.headers["content-security-policy"]

    refused = await client.put(
        "/company/logo", files={"file": ("a.svg", b"<svg", "image/svg+xml")}, cookies=cookie
    )
    assert refused.status_code == 400 and refused.json()["detail"] == "logo_svg"


async def test_pending_grant_fulfills_on_login(
    client: AsyncClient, app_session_factory: async_sessionmaker[AsyncSession]
):
    tenant, admin = await _seed(app_session_factory)
    cookie = {"session": _session_cookie(admin)}
    domain = tenant.workspace_domain

    created = await client.post(
        "/apps",
        json={
            "name": "Grafana",
            "redirect_uris": ["https://grafana.example.com/login/generic_oauth"],
            "access_policy": "assigned",
        },
        cookies=cookie,
    )
    assert created.status_code == 201
    app_id = created.json()["id"]

    pending_email = f"newbie@{domain}"
    grants = await client.put(
        f"/apps/{app_id}/grants",
        json={"user_ids": [], "emails": [pending_email]},
        cookies=cookie,
    )
    assert grants.status_code == 200
    assert grants.json()["pending_emails"] == [pending_email]
    assert grants.json()["user_ids"] == []

    async with app_session_factory() as session:
        await set_tenant_rls(session, tenant.id)
        user = await upsert_user_from_oidc(
            session,
            email=pending_email,
            idp=IdentityProvider.google,
            oidc_sub=f"newbie-{uuid4().hex[:8]}",
            display_name="New Person",
            hosted_domain=domain,
        )
        await session.commit()
        user_id = user.id

    async with app_session_factory() as session:
        await set_tenant_rls(session, tenant.id)
        remaining = (
            await session.scalars(
                select(PendingAppGrant).where(PendingAppGrant.email == pending_email)
            )
        ).all()
        assert remaining == []
        grant = await session.scalar(
            select(AppGrant).where(AppGrant.user_id == user_id)
        )
        assert grant is not None

    listed = await client.get(f"/apps/{app_id}/grants", cookies=cookie)
    assert listed.json() == {"user_ids": [str(user_id)], "pending_emails": []}


async def test_pending_email_must_match_tenant_domain(
    client: AsyncClient, app_session_factory: async_sessionmaker[AsyncSession]
):
    _tenant, admin = await _seed(app_session_factory)
    cookie = {"session": _session_cookie(admin)}
    created = await client.post(
        "/apps",
        json={
            "name": "Outline",
            "redirect_uris": ["https://outline.example.com/auth/oidc.callback"],
            "access_policy": "assigned",
        },
        cookies=cookie,
    )
    app_id = created.json()["id"]
    bad = await client.put(
        f"/apps/{app_id}/grants",
        json={"emails": ["outsider@other-company.com"]},
        cookies=cookie,
    )
    assert bad.status_code == 400
    assert bad.json()["detail"] == "email_domain_mismatch"
