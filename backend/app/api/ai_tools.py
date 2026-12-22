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

from app.ai_tools.requests import MAX_OPEN, approve, reject, request_state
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
from app.auth.rls import lock_tenant
from app.config import settings
from app.db import get_db
from app.models import AiToolRequest, AiToolToken, AuditEventType, Tenant, User, UserRole

router = APIRouter(prefix="/ai-tools", tags=["ai-tools"])


def mcp_url() -> str:
    return f"{settings.public_origin.rstrip('/')}/mcp"


def _check_tools(value: list[str] | None) -> list[str] | None:
    from app.mcp.server import TOOL_NAMES

    if value is None:
        return None
    picked = [name for name in TOOL_NAMES if name in set(value)]
    if len(picked) != len(set(value)):
        raise ValueError("unknown_tool")
    if not picked:
        raise ValueError("no_tools")
    return picked


class AiToolIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    can_write: bool = False
    expires_in_days: int = 90
    # None: every tool the access allows.
    allowed_tools: list[str] | None = None

    @field_validator("allowed_tools")
    @classmethod
    def _tools(cls, value: list[str] | None) -> list[str] | None:
        return _check_tools(value)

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


class AiToolLimitIn(BaseModel):
    allowed_tools: list[str] | None

    @field_validator("allowed_tools")
    @classmethod
    def _tools(cls, value: list[str] | None) -> list[str] | None:
        return _check_tools(value)


class AiToolOut(BaseModel):
    id: UUID
    name: str
    allowed_tools: list[str] | None = None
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


class McpToolInfo(BaseModel):
    name: str
    write: bool
    # Not part of "all tools": an admin switches it on per token.
    opt_in: bool = False


class AiToolsOut(BaseModel):
    mcp_url: str
    max_tokens: int
    approval_required: bool = True
    tools: list[AiToolOut]
    mcp_tools: list[McpToolInfo] = []


def _out(row: AiToolToken, viewer: User) -> AiToolOut:
    return AiToolOut(
        id=row.id,
        name=row.name,
        owner_email=row.user.email if row.user else "",
        owner_name=row.user.display_name if row.user else None,
        mine=row.user_id == viewer.id,
        can_write=row.can_write,
        allowed_tools=row.allowed_tools,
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
    from app.mcp.server import OPT_IN_TOOLS, TOOLS

    return AiToolsOut(
        mcp_url=mcp_url(),
        max_tokens=MAX_TOKENS,
        tools=[_out(row, admin) for row in rows],
        mcp_tools=[
            McpToolInfo(
                name=t["name"], write=bool(t.get("write")), opt_in=t["name"] in OPT_IN_TOOLS
            )
            for t in TOOLS
        ],
        approval_required=admin.tenant.ai_approval_required if admin.tenant else True,
    )


class ApprovalIn(BaseModel):
    approval_required: bool


@router.put("/approval", response_model=ApprovalIn)
async def set_approval(
    body: ApprovalIn,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> ApprovalIn:
    """Whether deactivate_user from an AI tool waits for approval. The other write tools
    always wait. Dashboard sessions only: /mcp never reads session cookies, and no MCP
    tool changes settings."""
    tenant = await db.get(Tenant, admin.tenant_id)
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="company_not_found")
    # Removing the human check is the owner's call, like the sign-in policy. Any admin
    # may switch it back on.
    if not body.approval_required and tenant.owner_user_id != admin.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="owner_required")
    if tenant.ai_approval_required != body.approval_required:
        tenant.ai_approval_required = body.approval_required
        await record_admin_event(
            db,
            actor=admin,
            event_type=AuditEventType.ai_approval_changed,
            request=request,
            details={"approval_required": body.approval_required},
        )
    await db.commit()
    return ApprovalIn(approval_required=tenant.ai_approval_required)


@router.post("", response_model=AiToolCreated, status_code=status.HTTP_201_CREATED)
async def create_ai_tool(
    body: AiToolIn,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AiToolCreated:
    # One at a time per company, or parallel requests would all pass the count below.
    await lock_tenant(db, admin.tenant_id)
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
        allowed_tools=body.allowed_tools,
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
            **({"tools": body.allowed_tools} if body.allowed_tools is not None else {}),
        },
    )
    out = _out(row, admin)
    await db.commit()
    return AiToolCreated(**out.model_dump(), token=raw, mcp_url=mcp_url())


@router.patch("/{tool_id}", response_model=AiToolOut)
async def limit_ai_tool(
    tool_id: UUID,
    body: AiToolLimitIn,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AiToolOut:
    """Change which tools a token or signed-in connection may call. Any admin can."""
    row = await db.scalar(
        select(AiToolToken)
        .where(AiToolToken.id == tool_id, AiToolToken.tenant_id == admin.tenant_id)
        .options(selectinload(AiToolToken.user))
    )
    if row is None or row.revoked_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ai_tool_not_found")
    row.allowed_tools = body.allowed_tools
    await record_admin_event(
        db,
        actor=admin,
        event_type=AuditEventType.ai_tool_changed,
        request=request,
        details={"name": row.name, "tools": body.allowed_tools or "all"},
    )
    out = _out(row, admin)
    await db.commit()
    return out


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


# ---------- requests an AI tool made that wait for an admin ----------


class AiToolRequestOut(BaseModel):
    id: UUID
    action: str
    tool_name: str
    requested_by: str | None
    target_email: str
    target_name: str | None
    target_is_admin: bool
    app_name: str | None
    state: str
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None
    decided_by: str | None


def _request_out(row: AiToolRequest) -> AiToolRequestOut:
    return AiToolRequestOut(
        id=row.id,
        action=row.action,
        tool_name=row.token_name,
        requested_by=row.requested_by.email if row.requested_by else None,
        target_email=row.target.email if row.target else "",
        target_name=row.target.display_name if row.target else None,
        target_is_admin=row.target is not None and row.target.role == UserRole.admin,
        app_name=row.app.name if row.app else None,
        state=request_state(row),
        created_at=row.created_at,
        expires_at=row.expires_at,
        decided_at=row.decided_at,
        decided_by=row.decided_by.email if row.decided_by else None,
    )


async def _load_request(db: AsyncSession, admin: User, request_id: UUID) -> AiToolRequest:
    row = await db.scalar(
        select(AiToolRequest)
        .where(AiToolRequest.id == request_id, AiToolRequest.tenant_id == admin.tenant_id)
        .options(
            selectinload(AiToolRequest.target),
            selectinload(AiToolRequest.app),
            selectinload(AiToolRequest.requested_by),
            selectinload(AiToolRequest.decided_by),
        )
        .with_for_update()
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="request_not_found")
    return row


@router.get("/requests", response_model=list[AiToolRequestOut])
async def list_requests(
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[AiToolRequestOut]:
    """Only requests still waiting, oldest first. Decided ones live in the audit log."""
    rows = (
        await db.scalars(
            select(AiToolRequest)
            .where(
                AiToolRequest.tenant_id == admin.tenant_id,
                AiToolRequest.status == "pending",
                AiToolRequest.expires_at > datetime.now(UTC),
            )
            .options(
                selectinload(AiToolRequest.target),
                selectinload(AiToolRequest.app),
                selectinload(AiToolRequest.requested_by),
                selectinload(AiToolRequest.decided_by),
            )
            .order_by(AiToolRequest.created_at)
            .limit(MAX_OPEN)
        )
    ).all()
    return [_request_out(row) for row in rows]


class BulkIn(BaseModel):
    # The requests the admin was looking at. One that came in since is left waiting, so
    # nobody approves something they have not seen.
    ids: list[UUID] = Field(min_length=1, max_length=MAX_OPEN)


class BulkFailure(BaseModel):
    email: str
    reason: str


class BulkOut(BaseModel):
    done: int
    failed: list[BulkFailure]


async def _pending_for_update(
    db: AsyncSession, admin: User, ids: list[UUID]
) -> list[AiToolRequest]:
    return list(
        (
            await db.scalars(
                select(AiToolRequest)
                .where(
                    AiToolRequest.tenant_id == admin.tenant_id,
                    AiToolRequest.id.in_(ids),
                    AiToolRequest.status == "pending",
                    AiToolRequest.expires_at > datetime.now(UTC),
                )
                .options(selectinload(AiToolRequest.target))
                .order_by(AiToolRequest.created_at)
                .limit(MAX_OPEN)
                .with_for_update()
            )
        ).all()
    )


@router.post("/requests/approve-all", response_model=BulkOut)
async def approve_all(
    body: BulkIn,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> BulkOut:
    """Approve the listed requests. One that breaks a rule (say, the last admin) is
    left waiting and reported; the others still go through."""
    done = 0
    failed: list[BulkFailure] = []
    for row in await _pending_for_update(db, admin, body.ids):
        email = row.target.email if row.target else ""
        try:
            async with db.begin_nested():
                await approve(db, row=row, admin=admin, request=request)
            done += 1
        except HTTPException as exc:
            failed.append(BulkFailure(email=email, reason=str(exc.detail)))
    await db.commit()
    return BulkOut(done=done, failed=failed)


@router.post("/requests/reject-all", response_model=BulkOut)
async def reject_all(
    body: BulkIn,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> BulkOut:
    done = 0
    for row in await _pending_for_update(db, admin, body.ids):
        await reject(db, row=row, admin=admin, request=request)
        done += 1
    await db.commit()
    return BulkOut(done=done, failed=[])


@router.post("/requests/{request_id}/approve", response_model=AiToolRequestOut)
async def approve_request(
    request_id: UUID,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AiToolRequestOut:
    row = await _load_request(db, admin, request_id)
    await approve(db, row=row, admin=admin, request=request)
    row.decided_by = admin
    out = _request_out(row)
    await db.commit()
    return out


@router.post("/requests/{request_id}/reject", response_model=AiToolRequestOut)
async def reject_request(
    request_id: UUID,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AiToolRequestOut:
    row = await _load_request(db, admin, request_id)
    await reject(db, row=row, admin=admin, request=request)
    row.decided_by = admin
    out = _request_out(row)
    await db.commit()
    return out
