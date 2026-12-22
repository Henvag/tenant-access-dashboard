"""Company invite links (copyable) and public invite lookup."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_admin
from app.db import get_db
from app.models import CompanyInviteToken, Tenant, User

router = APIRouter(tags=["invites"])

# An old link in a forwarded email shouldn't show the company's name for ever. It never
# lets anyone in by itself: people still sign in with an email on the company's domain.
INVITE_LINK_TTL = timedelta(days=30)


class CompanyInviteOut(BaseModel):
    token: str
    url: str
    created_at: datetime
    expires_at: datetime


class PublicInviteOut(BaseModel):
    tenant_name: str
    workspace_domain: str
    has_logo: bool = False


def _invite_url(request: Request, token: str) -> str:
    # Prefer the SPA origin (frontend) over the API host when behind a proxy.
    origin = request.headers.get("origin") or str(request.base_url).rstrip("/")
    return f"{origin}/?invite={token}"


def _new_token() -> str:
    return secrets.token_urlsafe(24)


def _out(request: Request, row: CompanyInviteToken) -> CompanyInviteOut:
    return CompanyInviteOut(
        token=row.token,
        url=_invite_url(request, row.token),
        created_at=row.created_at,
        expires_at=row.created_at + INVITE_LINK_TTL,
    )


def _expired(row: CompanyInviteToken) -> bool:
    return row.created_at + INVITE_LINK_TTL <= datetime.now(UTC)


async def open_invite(db: AsyncSession, token: str) -> CompanyInviteToken:
    """The invite behind a public link. 404 if it is unknown, replaced or expired."""
    row = None
    if token and len(token) <= 64:
        row = await db.scalar(select(CompanyInviteToken).where(CompanyInviteToken.token == token))
    if row is None or _expired(row):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="invite_not_found")
    return row


async def _replace(db: AsyncSession, admin: User) -> CompanyInviteToken:
    """A new link for the company. The one before it stops working."""
    new = {"token": _new_token(), "created_by": admin.id, "created_at": datetime.now(UTC)}
    row = await db.scalar(
        insert(CompanyInviteToken)
        .values(tenant_id=admin.tenant_id, **new)
        .on_conflict_do_update(index_elements=[CompanyInviteToken.tenant_id], set_=new)
        .returning(CompanyInviteToken),
        execution_options={"populate_existing": True},
    )
    await db.commit()
    return row


@router.get("/invites/company", response_model=CompanyInviteOut | None)
async def get_company_invite(
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> CompanyInviteOut | None:
    row = await db.scalar(
        select(CompanyInviteToken).where(CompanyInviteToken.tenant_id == admin.tenant_id)
    )
    if row is None or _expired(row):
        return None
    return _out(request, row)


@router.post("/invites/company", response_model=CompanyInviteOut, status_code=status.HTTP_200_OK)
async def ensure_company_invite(
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> CompanyInviteOut:
    """Return the company's invite link, making a new one if there is none or it expired."""
    row = await db.scalar(
        select(CompanyInviteToken).where(CompanyInviteToken.tenant_id == admin.tenant_id)
    )
    if row is None or _expired(row):
        row = await _replace(db, admin)
    return _out(request, row)


@router.post("/invites/company/rotate", response_model=CompanyInviteOut)
async def rotate_company_invite(
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> CompanyInviteOut:
    return _out(request, await _replace(db, admin))


@router.get("/public/invites/{token}", response_model=PublicInviteOut)
async def lookup_public_invite(
    token: str,
    db: AsyncSession = Depends(get_db),
) -> PublicInviteOut:
    """Unauthenticated: resolve invite token to company name + domain."""
    row = await open_invite(db, token)
    tenant = await db.scalar(select(Tenant).where(Tenant.id == row.tenant_id))
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="invite_not_found")
    return PublicInviteOut(
        tenant_name=tenant.name,
        workspace_domain=tenant.workspace_domain,
        has_logo=bool(tenant.logo_bytes),
    )
