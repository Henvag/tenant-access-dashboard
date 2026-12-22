"""Company logo stored on the tenant row (Render disk does not persist files),
downloading everything stored for the company, and deleting the whole company."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import StreamingResponse

from app.api.deps import get_current_user, require_admin
from app.api.invites import open_invite
from app.auth.audit import record_admin_event
from app.auth.company_export import build_export
from app.auth.deletion import delete_company
from app.billing import stripe_service
from app.db import get_db
from app.demo import is_demo_tenant
from app.logo import SVG, LogoError, accept_logo, clean_svg
from app.models import AuditEventType, Tenant, User
from app.rate_limit import export_limiter

router = APIRouter(tags=["company"])
logger = logging.getLogger("app.company")


def _require_owner(user: User) -> None:
    tenant = user.tenant
    if tenant is None or tenant.owner_user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="owner_required")


def _logo_response(tenant: Tenant) -> Response:
    if not tenant.logo_bytes or not tenant.logo_media_type:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="logo_not_found")
    content = bytes(tenant.logo_bytes)
    if tenant.logo_media_type == SVG:
        # Again on the way out, for logos stored before the rules in app/logo.py.
        try:
            content = clean_svg(content)
        except LogoError:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="logo_not_found"
            ) from None
    return Response(
        content=content,
        media_type=tenant.logo_media_type,
        headers={
            "Cache-Control": "private, max-age=60",
            "X-Content-Type-Options": "nosniff",
            # An SVG opened by its own address: no scripts, no outside files.
            "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:",
        },
    )


@router.get("/company/logo")
async def company_logo(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    tenant = await db.get(Tenant, user.tenant_id)
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="logo_not_found")
    return _logo_response(tenant)


@router.put("/company/logo", status_code=status.HTTP_204_NO_CONTENT)
async def upload_logo(
    file: UploadFile = File(...),
    user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Response:
    _require_owner(user)
    data = await file.read()
    try:
        media, data = accept_logo(data)
    except LogoError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)) from None
    tenant = await db.get(Tenant, user.tenant_id)
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="tenant_missing")
    tenant.logo_bytes = data
    tenant.logo_media_type = media
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/company/logo", status_code=status.HTTP_204_NO_CONTENT)
async def clear_logo(
    user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Response:
    _require_owner(user)
    tenant = await db.get(Tenant, user.tenant_id)
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="tenant_missing")
    tenant.logo_bytes = None
    tenant.logo_media_type = None
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/public/invites/{token}/logo")
async def public_invite_logo(token: str, db: AsyncSession = Depends(get_db)) -> Response:
    row = await open_invite(db, token)
    tenant = await db.get(Tenant, row.tenant_id)
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="invite_not_found")
    return _logo_response(tenant)


@router.get("/company/export.zip")
async def export_company(
    request: Request,
    user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    """Owner only. Everything stored for the company, as CSV files in a ZIP."""
    _require_owner(user)
    if is_demo_tenant(user.tenant_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="demo_read_only")
    if not export_limiter.allow(str(user.tenant_id)):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="rate_limited")

    now = datetime.now(UTC)
    archive, counts = await build_export(db, user.tenant, now=now)
    try:
        await record_admin_event(
            db,
            actor=user,
            event_type=AuditEventType.company_exported,
            request=request,
            details={"people": counts["people.csv"], "events": counts["audit-log.csv"]},
        )
        await db.commit()
    except BaseException:
        archive.close()
        raise

    def chunks():
        with archive:
            while chunk := archive.read(64 * 1024):
                yield chunk

    return StreamingResponse(
        chunks(),
        media_type="application/zip",
        headers={
            "Content-Disposition": (
                f'attachment; filename="tenant-access-{now.strftime("%Y-%m-%d")}.zip"'
            ),
            "Cache-Control": "no-store",
        },
    )


class DeleteCompanyIn(BaseModel):
    # The company's email domain, typed by the owner.
    confirm: str


@router.delete("/company", status_code=status.HTTP_204_NO_CONTENT)
async def delete_whole_company(
    body: DeleteCompanyIn,
    request: Request,
    user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Owner only. Cancels card billing, then removes the company and everything in it."""
    _require_owner(user)
    if is_demo_tenant(user.tenant_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="demo_read_only")
    tenant = await db.get(Tenant, user.tenant_id)
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="tenant_missing")
    if body.confirm.strip().lower() != tenant.workspace_domain:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="confirm_mismatch")

    stripe_service.cancel_subscription(tenant)
    tenant_id = tenant.id
    await delete_company(db, tenant_id)
    await db.commit()
    request.session.clear()
    logger.info("company deleted by its owner", extra={"tenant_id": str(tenant_id)})
    return Response(status_code=status.HTTP_204_NO_CONTENT)
