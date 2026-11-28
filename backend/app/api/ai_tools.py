"""AI tools: access tokens an admin makes so Claude, Codex or another MCP client can
use this workspace. The MCP endpoint itself is in app/mcp/server.py."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.ai_tools.tokens import (
    EXPIRY_DAYS,
    MAX_TOKENS,
    hash_token,
    new_token,
    token_hint,
    token_state,
)
from app.api.deps import require_admin
from app.auth.audit import record_admin_event
from app.config import settings
from app.db import get_db
from app.models import AiToolToken, AuditEventType, User

router = APIRouter(prefix="/ai-tools", tags=["ai-tools"])


def mcp_url() -> str:
    return f"{settings.public_origin.rstrip('/')}/mcp"


class AiToolIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    can_write: bool = False
    expires_in_days: int = 90

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("name_required")
        return cleaned

    @field_validator("expires_in_days")
    @classmethod
    def _expiry(cls, value: int) -> int:
        if value not in EXPIRY_DAYS:
            raise ValueError("expiry_not_allowed")
        return value


class AiToolOut(BaseModel):
    id: UUID
    name: str
    owner_email: str
    owner_name: str | None
    mine: bool
    can_write: bool
    # Connected by signing in (claude.ai, ChatGPT, Codex) rather than a pasted token.
    via_oauth: bool = False
    key_hint: str
    state: str
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None


class AiToolCreated(AiToolOut):
    # Shown once. Only its hash is stored.
    token: str
    mcp_url: str


class AiToolsOut(BaseModel):
    mcp_url: str
    max_tokens: int
    tools: list[AiToolOut]


def _out(row: AiToolToken, viewer: User) -> AiToolOut:
    return AiToolOut(
        id=row.id,
        name=row.name,
        owner_email=row.user.email if row.user else "",
        owner_name=row.user.display_name if row.user else None,
        mine=row.user_id == viewer.id,
        can_write=row.can_write,
        via_oauth=row.client_id is not None,
        key_hint=row.key_hint,
        state=token_state(row),
        created_at=row.created_at,
        expires_at=row.expires_at,
        last_used_at=row.last_used_at,
    )


@router.get("", response_model=AiToolsOut)
async def list_ai_tools(
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AiToolsOut:
    rows = (
        await db.scalars(
            select(AiToolToken)
            .where(AiToolToken.tenant_id == admin.tenant_id, AiToolToken.revoked_at.is_(None))
            .options(selectinload(AiToolToken.user))
            .order_by(AiToolToken.created_at.desc())
        )
    ).all()
    return AiToolsOut(
        mcp_url=mcp_url(),
        max_tokens=MAX_TOKENS,
        tools=[_out(row, admin) for row in rows],
    )


@router.post("", response_model=AiToolCreated, status_code=status.HTTP_201_CREATED)
async def create_ai_tool(
    body: AiToolIn,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AiToolCreated:
    active = await db.scalar(
        select(func.count())
        .select_from(AiToolToken)
        .where(
            AiToolToken.tenant_id == admin.tenant_id,
            AiToolToken.revoked_at.is_(None),
            AiToolToken.expires_at > datetime.now(UTC),
        )
    )
    if (active or 0) >= MAX_TOKENS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="ai_tool_limit_reached")

    raw = new_token(admin.tenant_id)
    now = datetime.now(UTC)
    row = AiToolToken(
        tenant_id=admin.tenant_id,
        user_id=admin.id,
        name=body.name,
        token_hash=hash_token(raw),
        key_hint=token_hint(raw),
        can_write=body.can_write,
        created_at=now,
        expires_at=now + timedelta(days=body.expires_in_days),
    )
    row.user = admin
    db.add(row)
    await db.flush()
    await record_admin_event(
        db,
        actor=admin,
        event_type=AuditEventType.ai_tool_created,
        request=request,
        details={
            "name": row.name,
            "access": "read_write" if row.can_write else "read",
            "expires_in_days": body.expires_in_days,
        },
    )
    out = _out(row, admin)
    await db.commit()
    return AiToolCreated(**out.model_dump(), token=raw, mcp_url=mcp_url())


@router.delete("/{tool_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_ai_tool(
    tool_id: UUID,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Any admin can revoke any token in the company, not only their own."""
    row = await db.scalar(
        select(AiToolToken)
        .where(AiToolToken.id == tool_id, AiToolToken.tenant_id == admin.tenant_id)
        .options(selectinload(AiToolToken.user))
    )
    if row is None or row.revoked_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ai_tool_not_found")
    row.revoked_at = datetime.now(UTC)
    await record_admin_event(
        db,
        actor=admin,
        event_type=AuditEventType.ai_tool_revoked,
        request=request,
        details={"name": row.name, "owner": row.user.email if row.user else None},
    )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
