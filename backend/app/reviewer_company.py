"""Sample data for the company an app-directory reviewer signs in to.

Directory reviewers (OpenAI, Anthropic) need an account that opens a company with
people, apps and activity, and it must not be the public demo, which can't connect AI
tools. Someone signs in with the reviewer account and registers "Demo Company AS".
Then, from backend/ with DATABASE_URL set to the app role:

    python -m app.reviewer_company reviewer@gmail.com            # shows what it would do
    python -m app.reviewer_company reviewer@gmail.com --apply    # does it

Run it again before a new review: it puts the sample people back as they were and adds
a fresh week of activity. It never edits old audit events, so the audit chain stays
whole. It refuses any company with another name, another owner, or people it didn't add.
"""

from __future__ import annotations

import argparse
import asyncio
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.audit import _append
from app.auth.rls import set_tenant_rls
from app.domain import workspace_key_for_email
from app.models import (
    AccessPolicy,
    AppGrant,
    AuditEvent,
    AuditEventType,
    IdentityProvider,
    OAuthClient,
    OAuthClientLookup,
    Tenant,
    User,
    UserRole,
)
from app.oauth.service import hash_secret, new_client_id

COMPANY = "Demo Company AS"
# Reserved name: no real Google or Microsoft account can have these addresses.
DOMAIN = "demo-company.example"

# key, name, role, days since last sign-in (None = never), deactivated
PEOPLE = (
    ("kari.testesen", "Kari Testesen", UserRole.admin, 1, False),
    ("ola.eksempel", "Ola Eksempel", UserRole.user, 2, False),
    ("erik.testesen", "Erik Testesen", UserRole.user, 45, False),
    ("maria.prove", "Maria Prøve", UserRole.user, None, False),
    ("jonas.sluttet", "Jonas Sluttet", UserRole.user, 60, True),
)
# name, who may open it, people assigned to it
APPS = (
    ("Grafana", AccessPolicy.everyone, ()),
    ("Outline", AccessPolicy.assigned, ("kari.testesen", "erik.testesen")),
    ("Gitea", AccessPolicy.admins, ()),
)
# hours ago, event, person, error code, details. All inside the Free plan's 14 days.
EVENTS = (
    (150, AuditEventType.login, "ola.eksempel", None, None),
    (149, AuditEventType.app_login, "ola.eksempel", None, {"app": "Grafana"}),
    (120, AuditEventType.app_login_denied, "ola.eksempel", "admins_only", {"app": "Gitea", "reason": "admins_only"}),
    (96, AuditEventType.login_failed, "jonas.sluttet", "user_disabled", None),
    (50, AuditEventType.login, "ola.eksempel", None, None),
    (26, AuditEventType.login, "kari.testesen", None, None),
    (25, AuditEventType.app_login, "kari.testesen", None, {"app": "Gitea"}),
)


class Refused(Exception):
    pass


def _email(key: str) -> str:
    return f"{key}@{DOMAIN}"


async def _reviewer_company(db: AsyncSession, owner_email: str) -> tuple[Tenant, User]:
    owner_email = owner_email.strip().lower()
    tenant = await db.scalar(
        select(Tenant).where(Tenant.workspace_domain == workspace_key_for_email(owner_email))
    )
    if tenant is None:
        raise Refused(f"{owner_email} has not registered a company yet.")
    if tenant.name != COMPANY:
        raise Refused(f'That company is not named "{COMPANY}".')
    await set_tenant_rls(db, tenant.id)
    owner = await db.scalar(
        select(User).where(User.tenant_id == tenant.id, func.lower(User.email) == owner_email)
    )
    if owner is None or tenant.owner_user_id != owner.id:
        raise Refused(f"{owner_email} does not own that company.")
    ours = {_email(key) for key, *_ in PEOPLE} | {owner_email}
    others = [
        email
        for email in await db.scalars(select(User.email).where(User.tenant_id == tenant.id))
        if email not in ours
    ]
    if others:
        raise Refused(f"{len(others)} people in that company are not sample people.")
    return tenant, owner


async def fill(db: AsyncSession, owner_email: str) -> dict[str, int]:
    """Add or reset the sample data. The caller commits, or rolls back for a dry run."""
    tenant, owner = await _reviewer_company(db, owner_email)
    now = datetime.now(UTC)
    added = {"people": 0, "apps": 0, "events": 0}

    users: dict[str, User] = {}
    for key, name, role, days, disabled in PEOPLE:
        user = await db.scalar(
            select(User).where(User.tenant_id == tenant.id, User.email == _email(key))
        )
        if user is None:
            user = User(
                tenant_id=tenant.id,
                email=_email(key),
                idp=IdentityProvider.google,
                oidc_sub=f"reviewer-sample:{key}",
            )
            db.add(user)
            added["people"] += 1
        user.display_name = name
        user.role = role
        user.last_login_at = now - timedelta(days=days) if days is not None else None
        user.disabled_at = now - timedelta(days=30) if disabled else None
        users[key] = user
    await db.flush()

    for name, policy, assigned in APPS:
        app = await db.scalar(
            select(OAuthClient).where(OAuthClient.tenant_id == tenant.id, OAuthClient.name == name)
        )
        if app is None:
            client_id = new_client_id()
            # The secret is thrown away, so nothing can ever finish a sign-in to it.
            app = OAuthClient(
                tenant_id=tenant.id,
                name=name,
                client_id=client_id,
                client_secret_hash=hash_secret(secrets.token_urlsafe(32)),
                redirect_uris=[f"https://{name.lower()}.{DOMAIN}/callback"],
                access_policy=policy,
                created_by=owner.id,
            )
            db.add(app)
            db.add(OAuthClientLookup(client_id=client_id, tenant_id=tenant.id))
            added["apps"] += 1
        app.access_policy = policy
        app.disabled_at = None
        await db.flush()
        granted = set(
            await db.scalars(select(AppGrant.user_id).where(AppGrant.client_pk == app.id))
        )
        for key in assigned:
            if users[key].id not in granted:
                db.add(
                    AppGrant(
                        tenant_id=tenant.id,
                        client_pk=app.id,
                        user_id=users[key].id,
                        granted_by=owner.id,
                    )
                )

    for hours, event_type, key, error, details in EVENTS:
        await _append(
            db,
            AuditEvent(
                tenant_id=tenant.id,
                user_id=users[key].id,
                email=_email(key),
                event_type=event_type,
                idp=IdentityProvider.google,
                error_code=error,
                ip_address="203.0.113.10",  # RFC 5737 documentation address
                user_agent="reviewer-sample",
                details=details,
                created_at=now - timedelta(hours=hours),
            ),
        )
        added["events"] += 1
    await db.flush()
    return added


async def _main(owner_email: str, apply: bool) -> int:
    from app.db import SessionLocal, engine

    try:
        async with SessionLocal() as db:
            try:
                added = await fill(db, owner_email)
            except (Refused, ValueError) as exc:
                print(f"Refused: {exc}")
                return 1
            if apply:
                await db.commit()
            else:
                await db.rollback()
        verb = "Added" if apply else "Dry run, would add"
        print(f"{verb}: {added['people']} people, {added['apps']} apps, {added['events']} events.")
        return 0
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fill the directory reviewer's company.")
    parser.add_argument("owner_email")
    parser.add_argument("--apply", action="store_true", help="save the changes")
    options = parser.parse_args()
    raise SystemExit(asyncio.run(_main(options.owner_email, options.apply)))
