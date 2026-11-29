"""Risky actions an AI tool asks for wait here until an admin approves them.

The model never deactivates anyone on its own. ``deactivate_user`` over MCP makes a
pending request; an admin approves or rejects it under AI tools in the dashboard,
and the approval runs as that admin, with that admin's rules.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.audit import record_admin_event
from app.models import AiToolRequest, AiToolToken, AuditEventType, Tenant, User

REQUEST_HOURS = 24
DEACTIVATE = "deactivate_user"


def request_state(row: AiToolRequest, now: datetime | None = None) -> str:
    if row.status != "pending":
        return row.status
    now = now or datetime.now(UTC)
    expires = row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=UTC)
    return "expired" if expires <= now else "pending"


async def open_request_for(db: AsyncSession, tenant_id, target: User) -> AiToolRequest | None:
    now = datetime.now(UTC)
    return await db.scalar(
        select(AiToolRequest)
        .where(
            AiToolRequest.tenant_id == tenant_id,
            AiToolRequest.target_user_id == target.id,
            AiToolRequest.action == DEACTIVATE,
            AiToolRequest.status == "pending",
            AiToolRequest.expires_at > now,
        )
        .order_by(AiToolRequest.created_at.desc())
        .limit(1)
    )


async def ask_to_deactivate(
    db: AsyncSession, *, token: AiToolToken, actor: User, target: User, request: Request
) -> tuple[AiToolRequest, bool]:
    """Make (or reuse) a pending request. Returns the request and whether it is new."""
    existing = await open_request_for(db, actor.tenant_id, target)
    if existing is not None:
        return existing, False
    now = datetime.now(UTC)
    row = AiToolRequest(
        tenant_id=actor.tenant_id,
        token_id=token.id,
        token_name=token.name,
        requested_by_id=actor.id,
        action=DEACTIVATE,
        target_user_id=target.id,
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
        details={"action": DEACTIVATE, "target": target.email, "via": token.name},
    )
    return row, True


async def approve(
    db: AsyncSession, *, row: AiToolRequest, admin: User, request: Request
) -> None:
    """Run the request as ``admin``. Raises HTTPException with the usual error codes."""
    from app.api.users import _apply_disabled

    state = request_state(row)
    if state != "pending":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"request_{state}")
    target = await db.get(User, row.target_user_id)
    if target is None or target.tenant_id != admin.tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="user_not_found")
    owner_id = await db.scalar(select(Tenant.owner_user_id).where(Tenant.id == admin.tenant_id))
    await _apply_disabled(
        db,
        actor=admin,
        target=target,
        disabled=True,
        actor_is_owner=owner_id is not None and admin.id == owner_id,
        target_is_owner=owner_id is not None and target.id == owner_id,
        request=request,
        via=row.token_name,
    )
    row.status = "approved"
    row.decided_at = datetime.now(UTC)
    row.decided_by_id = admin.id


async def reject(
    db: AsyncSession, *, row: AiToolRequest, admin: User, request: Request
) -> None:
    state = request_state(row)
    if state != "pending":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"request_{state}")
    target = await db.get(User, row.target_user_id)
    row.status = "rejected"
    row.decided_at = datetime.now(UTC)
    row.decided_by_id = admin.id
    await record_admin_event(
        db,
        actor=admin,
        event_type=AuditEventType.ai_action_rejected,
        request=request,
        details={
            "action": row.action,
            "target": target.email if target else None,
            "via": row.token_name,
        },
    )
