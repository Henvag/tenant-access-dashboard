"""The owner can download everything stored for the company, and only that."""

import base64
import csv
import io
import json
import zipfile
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from itsdangerous import TimestampSigner
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import main
from app.auth.company_export import EXPORTED, NOT_EXPORTED
from app.auth.rls import set_tenant_rls
from app.config import settings
from app.db import get_db
from app.demo import ensure_demo_owner
from app.models import (
    AiToolRequest,
    AiToolToken,
    AppAccount,
    AppGrant,
    AuditEvent,
    AuditEventType,
    IdentityProvider,
    OAuthClient,
    PartnerInvite,
    PendingAppGrant,
    Tenant,
    TenantDomain,
    User,
    UserRole,
    WebhookDelivery,
    WebhookEndpoint,
)
from app.rate_limit import export_limiter

pytestmark = pytest.mark.asyncio

NOW = datetime.now(UTC)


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
    export_limiter.reset()
    async with AsyncClient(transport=ASGITransport(app=main.app), base_url="http://t") as http:
        yield http
    main.app.dependency_overrides.clear()


async def _company(factory, prefix: str) -> tuple[Tenant, User, User]:
    """A company with a row in every exported table. Secrets are all 'hush-...'."""
    suffix = uuid4().hex[:8]
    domain = f"{prefix}-{suffix}.no"
    async with factory() as session:
        tenant = Tenant(
            name=f"{prefix} Blåbær", workspace_domain=domain, ask_secret="hush-ask",
            logo_bytes=b"png-bytes", logo_media_type="image/png",
        )
        session.add(tenant)
        await session.commit()
    async with factory() as session:
        await set_tenant_rls(session, tenant.id)
        owner, kari = (
            User(
                tenant_id=tenant.id, email=f"{name}@{domain}", idp=IdentityProvider.google,
                oidc_sub=f"{name}-{suffix}", role=role, display_name=shown,
            )
            for name, role, shown in (
                ("owner", UserRole.admin, "Øystein Ås"),
                ("kari", UserRole.admin, "=HYPERLINK(1)"),
            )
        )
        session.add_all([owner, kari])
        await session.flush()
        (await session.get(Tenant, tenant.id)).owner_user_id = owner.id
        app = OAuthClient(
            tenant_id=tenant.id, name="Grafana", client_id=f"c-{suffix}",
            client_secret_hash="hush-client", redirect_uris=["https://g.no/cb"],
            signout_secret="hush-signout", provision_secret="hush-provision", created_by=owner.id,
        )
        endpoint = WebhookEndpoint(
            tenant_id=tenant.id, url="https://x.no/h", secret_encrypted="hush-webhook",
            secret_hint="hint", created_by=owner.id,
        )
        token = AiToolToken(
            tenant_id=tenant.id, user_id=kari.id, name="Claude", token_hash=f"hush-{suffix}",
            key_hint="hint", expires_at=NOW + timedelta(days=9),
        )
        session.add_all([app, endpoint, token])
        await session.flush()
        session.add_all(
            [
                AppGrant(tenant_id=tenant.id, client_pk=app.id, user_id=kari.id, granted_by=owner.id),
                PendingAppGrant(tenant_id=tenant.id, client_pk=app.id, email=f"ny@{domain}"),
                AppAccount(
                    tenant_id=tenant.id, client_pk=app.id, user_id=kari.id, email=kari.email,
                    remote_id="U1", status="active",
                ),
                TenantDomain(tenant_id=tenant.id, domain=f"x-{domain}", verification_token="hush-dns"),
                PartnerInvite(
                    tenant_id=tenant.id, email=f"it@partner-{suffix}.no", expires_at=NOW,
                    created_by=owner.id,
                ),
                WebhookDelivery(
                    tenant_id=tenant.id, endpoint_id=endpoint.id, event_type="login",
                    payload={"type": "login"}, status="succeeded",
                ),
                AiToolRequest(
                    tenant_id=tenant.id, token_id=token.id, token_name="Claude",
                    requested_by_id=kari.id, action="grant_app_access", target_user_id=kari.id,
                    client_pk=app.id,
                    expires_at=NOW,
                ),
                # Older than the free plan shows.
                AuditEvent(
                    tenant_id=tenant.id, user_id=kari.id, email=kari.email,
                    event_type=AuditEventType.login, idp=IdentityProvider.google,
                    ip_address="198.51.100.7", user_agent="Firefox",
                    created_at=NOW - timedelta(days=100),
                ),
            ]
        )
        await session.commit()
    return tenant, owner, kari


def _open(content: bytes) -> tuple[zipfile.ZipFile, dict[str, list[dict]]]:
    archive = zipfile.ZipFile(io.BytesIO(content))
    assert archive.testzip() is None
    tables = {
        name: list(csv.DictReader(io.StringIO(archive.read(name).decode("utf-8-sig"))))
        for name in archive.namelist()
        if name.endswith(".csv")
    }
    return archive, tables


async def test_owner_gets_everything_but_secrets_and_other_companies(app_session_factory, client):
    tenant, owner, kari = await _company(app_session_factory, "min")
    other, _, _ = await _company(app_session_factory, "annen")

    response = await client.get("/company/export.zip", cookies=_cookie(owner))
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["cache-control"] == "no-store"
    archive, tables = _open(response.content)

    assert {name: len(rows) for name, rows in tables.items()} == {
        "people.csv": 2,
        "apps.csv": 1,
        "app-access.csv": 2,
        "app-accounts.csv": 1,
        "domains.csv": 1,
        "outside-admins.csv": 1,
        "webhooks.csv": 1,
        "webhook-deliveries.csv": 1,
        "ai-tools.csv": 1,
        "ai-tool-requests.csv": 1,
        "audit-log.csv": 1,
    }
    company = json.loads(archive.read("company.json"))
    assert company["owner"] == owner.email and company["ask"]["own_ai_key"] is True
    assert archive.read("logo.png") == b"png-bytes"
    readme = archive.read("README.txt").decode()
    assert all(name in readme for name in [*tables, "company.json"])

    by_email = {row["email"]: row for row in tables["people.csv"]}
    assert by_email[owner.email]["name"] == "Øystein Ås"
    assert by_email[kari.email]["name"] == "'=HYPERLINK(1)"
    assert {(r["email"], r["status"]) for r in tables["app-access.csv"]} == {
        (kari.email, "active"),
        (f"ny@{tenant.workspace_domain}", "waiting_for_first_sign_in"),
    }
    asked = tables["ai-tool-requests.csv"][0]
    assert (asked["action"], asked["app"]) == ("grant_app_access", "Grafana")
    assert tables["audit-log.csv"][0]["ip_address"] == "198.51.100.7"

    everything = b"\n".join(archive.read(name) for name in archive.namelist()).decode()
    assert "hush" not in everything
    assert other.workspace_domain not in everything and str(other.id) not in everything

    async with app_session_factory() as session:
        await set_tenant_rls(session, tenant.id)
        logged = await session.scalar(
            select(AuditEvent).where(AuditEvent.event_type == AuditEventType.company_exported)
        )
        assert logged.email == owner.email and logged.details == {"people": 2, "events": 1}


async def test_only_the_owner_and_not_too_often(app_session_factory, client):
    _, owner, kari = await _company(app_session_factory, "sperre")
    response = await client.get("/company/export.zip", cookies=_cookie(kari))
    assert response.status_code == 403 and response.json()["detail"] == "owner_required"
    assert (await client.get("/company/export.zip")).status_code == 401

    codes = [
        (await client.get("/company/export.zip", cookies=_cookie(owner))).status_code
        for _ in range(export_limiter.limit + 1)
    ]
    assert codes == [200] * export_limiter.limit + [429]


async def test_demo_cannot_export(app_session_factory, client):
    async with app_session_factory() as session:
        owner = await ensure_demo_owner(session)
        cookie = _cookie(owner)
        await session.commit()
    response = await client.get("/company/export.zip", cookies=cookie)
    assert response.status_code == 403 and response.json()["detail"] == "demo_read_only"


async def test_every_company_table_is_exported_or_left_out_on_purpose(app_engine):
    async with app_engine.connect() as connection:
        tables = set(
            await connection.scalars(
                text(
                    "SELECT table_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND column_name = 'tenant_id'"
                )
            )
        )
    assert not EXPORTED & NOT_EXPORTED.keys()
    assert tables == EXPORTED | NOT_EXPORTED.keys()
