"""Risky actions an AI tool asks for wait here until an admin approves them.

The model never changes anyone's access on its own. The write tools over MCP make a
pending request; an admin approves or rejects it under AI tools in the dashboard,
and the approval runs as that admin, with that admin's rules. Everything is checked
again at approval, since a lot can change while a request waits.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.audit import record_admin_event
from app.models import (
    AccessPolicy,
    AiToolRequest,
    AiToolToken,
    AuditEventType,
    OAuthClient,
    Tenant,
    User,
)

REQUEST_HOURS = 24
# As many as the dashboard lists. No request may wait where an admin can't see it.
MAX_OPEN = 200

DEACTIVATE = "deactivate_user"
REACTIVATE = "reactivate_user"
GRANT_APP = "grant_app_access"
REMOVE_APP = "remove_app_access"


class QueueFull(Exception):
    """The company already has MAX_OPEN requests waiting."""


def request_state(row: AiToolRequest, now: datetime | None = None) -> str:
    if row.status != "pending":
        return row.status
    now = now or datetime.now(UTC)
    expires = row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=UTC)
    return "expired" if expires <= now else "pending"


async def open_request_for(
    db: AsyncSession,
    tenant_id,
    target: User,
    action: str = DEACTIVATE,
    app: OAuthClient | None = None,
) -> AiToolRequest | None:
    now = datetime.now(UTC)
    return await db.scalar(
        select(AiToolRequest)
        .where(
            AiToolRequest.tenant_id == tenant_id,
            AiToolRequest.target_user_id == target.id,
            AiToolRequest.action == action,
            AiToolRequest.client_pk == app.id if app else AiToolRequest.client_pk.is_(None),
            AiToolRequest.status == "pending",
            AiToolRequest.expires_at > now,
        )
        .order_by(AiToolRequest.created_at.desc())
        .limit(1)
    )


def _details(action: str, target: User | None, app: OAuthClient | None, via: str) -> dict:
    details = {"action": action, "target": target.email if target else None, "via": via}
    if app is not None:
        details["app"] = app.name
    return details


async def ask_for_approval(
    db: AsyncSession,
    *,
    action: str,
    token: AiToolToken,
    actor: User,
    target: User,
    request: Request,
    app: OAuthClient | None = None,
) -> tuple[AiToolRequest, bool]:
    """Make (or reuse) a pending request. Returns the request and whether it is new."""
    existing = await open_request_for(db, actor.tenant_id, target, action, app)
    if existing is not None:
        return existing, False
    now = datetime.now(UTC)
    waiting = await db.scalar(
        select(func.count())
        .select_from(AiToolRequest)
        .where(
            AiToolRequest.tenant_id == actor.tenant_id,
            AiToolRequest.status == "pending",
            AiToolRequest.expires_at > now,
        )
    )
    if (waiting or 0) >= MAX_OPEN:
        raise QueueFull
    row = AiToolRequest(
        tenant_id=actor.tenant_id,
        token_id=token.id,
        token_name=token.name,
        requested_by_id=actor.id,
        action=action,
        target_user_id=target.id,
        client_pk=app.id if app else None,
        status="pending",
        created_at=now,
        expires_at=now + timedelta(hours=REQUEST_HOURS),
    )
    db.add(row)
    await db.flush()
    await record_admin_event(
        db,
        actor=actor,
        event_type=AuditEventType.ai_action_requested,
        request=request,
        details=_details(action, target, app, token.name),
    )
    return row, True


async def _app_of(db: AsyncSession, row: AiToolRequest, tenant_id) -> OAuthClient | None:
    if row.client_pk is None:
        return None
    return await db.scalar(
        select(OAuthClient).where(
            OAuthClient.id == row.client_pk, OAuthClient.tenant_id == tenant_id
        )
    )


async def approve(
    db: AsyncSession, *, row: AiToolRequest, admin: User, request: Request
) -> None:
    """Run the request as ``admin``. Raises HTTPException with the usual error codes."""
    state = request_state(row)
    if state != "pending":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"request_{state}")
    target = await db.get(User, row.target_user_id)
    if target is None or target.tenant_id != admin.tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="user_not_found")
    if row.action in (DEACTIVATE, REACTIVATE):
        await _run_person(db, row=row, admin=admin, target=target, request=request)
    elif row.action in (GRANT_APP, REMOVE_APP):
        await _run_app(db, row=row, admin=admin, target=target, request=request)
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="unknown_action")
    row.status = "approved"
    row.decided_at = datetime.now(UTC)
    row.decided_by_id = admin.id


async def _run_person(
    db: AsyncSession, *, row: AiToolRequest, admin: User, target: User, request: Request
) -> None:
    from app.api.users import _apply_disabled

    owner_id = await db.scalar(select(Tenant.owner_user_id).where(Tenant.id == admin.tenant_id))
    await _apply_disabled(
        db,
        actor=admin,
        target=target,
        disabled=row.action == DEACTIVATE,
        actor_is_owner=owner_id is not None and admin.id == owner_id,
        target_is_owner=owner_id is not None and target.id == owner_id,
        request=request,
        via=row.token_name,
    )


async def _run_app(
    db: AsyncSession, *, row: AiToolRequest, admin: User, target: User, request: Request
) -> None:
    from app.api.apps import change_person_grant

    app = await _app_of(db, row, admin.tenant_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="app_not_found")
    if app.access_policy != AccessPolicy.assigned:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="app_not_assigned")
    if row.action == GRANT_APP and target.disabled_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="person_deactivated")
    await change_person_grant(
        db,
        admin=admin,
        client=app,
        target=target,
        granted=row.action == GRANT_APP,
        request=request,
        via=row.token_name,
    )


async def reject(
    db: AsyncSession, *, row: AiToolRequest, admin: User, request: Request
) -> None:
    state = request_state(row)
    if state != "pending":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"request_{state}")
    target = await db.get(User, row.target_user_id)
    app = await _app_of(db, row, admin.tenant_id)
    row.status = "rejected"
    row.decided_at = datetime.now(UTC)
    row.decided_by_id = admin.id
    await record_admin_event(
        db,
        actor=admin,
        event_type=AuditEventType.ai_action_rejected,
        request=request,
        details=_details(row.action, target, app, row.token_name),
    )
