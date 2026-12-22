from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_admin
from app.auth.audit import record_admin_event, record_role_change, record_user_access_change
from app.ai_tools.tokens import revoke_tokens_of
from app.auth.deletion import forget_person
from app.auth.partners import MAX_OUTSIDE_ADMINS, count_outside_admins
from app.auth.rls import lock_tenant
from app.db import get_db
from app.models import AuditEventType, Tenant, User, UserRole
from app.provisioning import service as provisioning
from app.oauth.logout import (
    apps_for_person,
    end_app_sessions,
    offboarding_details,
    restore_app_access,
)
from app.schemas.user import PersonAppOut, TenantUserOut, UserPatch

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=list[TenantUserOut])
async def list_users(
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[TenantUserOut]:
    owner_id = await _owner_id(db, admin.tenant_id)
    result = await db.scalars(
        select(User)
        .where(User.tenant_id == admin.tenant_id)
        .order_by(User.role.asc(), User.email.asc())
    )
    return [_to_out(user, owner_id) for user in result.all()]


@router.get("/{user_id}/apps", response_model=list[PersonAppOut])
async def list_person_apps(
    user_id: UUID,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[PersonAppOut]:
    """What disabling this person would cut off: their apps and whether each logs out now."""
    target = await db.scalar(
        select(User).where(User.id == user_id, User.tenant_id == admin.tenant_id)
    )
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="user_not_found")
    return [
        PersonAppOut(
            name=app.client.name,
            client_id=app.client.client_id,
            has_access=app.has_access,
            can_log_out=app.can_log_out,
            last_used_at=app.last_used_at,
        )
        for app in await apps_for_person(db, target)
    ]


@router.patch("/{user_id}", response_model=TenantUserOut)
async def patch_user(
    user_id: UUID,
    body: UserPatch,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> TenantUserOut:
    target = await db.scalar(
        select(User).where(User.id == user_id, User.tenant_id == admin.tenant_id)
    )
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="user_not_found")

    owner_id = await _owner_id(db, admin.tenant_id)
    actor_is_owner = owner_id is not None and admin.id == owner_id
    target_is_owner = owner_id is not None and target.id == owner_id

    if body.disabled is not None:
        await _apply_disabled(
            db,
            actor=admin,
            target=target,
            disabled=body.disabled,
            actor_is_owner=actor_is_owner,
            target_is_owner=target_is_owner,
            request=request,
        )
    else:
        assert body.role is not None
        await _apply_role(
            db,
            actor=admin,
            target=target,
            new_role=body.role,
            actor_is_owner=actor_is_owner,
            target_is_owner=target_is_owner,
            request=request,
        )

    out = _to_out(target, owner_id)
    await db.commit()
    return out


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: UUID,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Owner only. The person's audit events stay, without their email or IP."""
    owner_id = await _owner_id(db, admin.tenant_id)
    if owner_id is None or admin.id != owner_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="owner_required")
    target = await db.scalar(
        select(User).where(User.id == user_id, User.tenant_id == admin.tenant_id)
    )
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="user_not_found")
    if target.id == owner_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="cannot_delete_owner")

    # Same as switching off: apps with back-channel logout end their sessions now.
    apps = await end_app_sessions(db, target)
    await forget_person(db, target)
    await record_admin_event(
        db,
        actor=admin,
        event_type=AuditEventType.user_deleted,
        request=request,
        details=offboarding_details(admin, apps),
    )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _owner_id(db: AsyncSession, tenant_id: UUID) -> UUID | None:
    return await db.scalar(select(Tenant.owner_user_id).where(Tenant.id == tenant_id))


async def _apply_disabled(
    db: AsyncSession,
    *,
    actor: User,
    target: User,
    disabled: bool,
    actor_is_owner: bool,
    target_is_owner: bool,
    request: Request,
    via: str | None = None,
) -> None:
    """Switch a person off or on. ``via`` names the AI tool that asked, for the audit log."""
    currently_disabled = target.disabled_at is not None
    if currently_disabled == disabled:
        return

    if disabled:
        if target.id == actor.id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="cannot_disable_self",
            )
        if target_is_owner:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="cannot_disable_owner",
            )
        if not actor_is_owner and target.role == UserRole.admin:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="cannot_disable_admin",
            )
        if target.role == UserRole.admin:
            active_admins = await db.scalar(
                select(func.count())
                .select_from(User)
                .where(
                    User.tenant_id == actor.tenant_id,
                    User.role == UserRole.admin,
                    User.disabled_at.is_(None),
                )
            )
            if (active_admins or 0) <= 1:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="cannot_disable_last_admin",
                )
        target.disabled_at = datetime.now(UTC)
        details = offboarding_details(actor, await end_app_sessions(db, target))
        revoked = await revoke_tokens_of(db, target)
        if revoked:
            details["ai_tools_revoked"] = revoked
    else:
        if target.external:
            await lock_tenant(db, actor.tenant_id)
            if await count_outside_admins(db, actor.tenant_id) >= MAX_OUTSIDE_ADMINS:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="outside_admin_limit",
                )
        target.disabled_at = None
        details = {"by": actor.email}
        restored = await restore_app_access(db, target)
        if restored:
            details["apps"] = restored

    if via:
        details["via"] = via
    await provisioning.schedule_person(db, target)
    await record_user_access_change(
        db,
        actor=actor,
        target=target,
        disabled=disabled,
        request=request,
        details=details,
    )


async def _apply_role(
    db: AsyncSession,
    *,
    actor: User,
    target: User,
    new_role: UserRole,
    actor_is_owner: bool,
    target_is_owner: bool,
    request: Request,
) -> None:
    if not actor_is_owner:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="owner_required",
        )
    if target.id == actor.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="cannot_change_own_role",
        )
    if target_is_owner:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="cannot_change_owner_role",
        )
    if target.external:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="outside_admin_role_fixed",
        )
    if target.role == new_role:
        return

    if new_role == UserRole.user and target.role == UserRole.admin:
        active_admins = await db.scalar(
            select(func.count())
            .select_from(User)
            .where(
                User.tenant_id == actor.tenant_id,
                User.role == UserRole.admin,
                User.disabled_at.is_(None),
            )
        )
        if (active_admins or 0) <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="cannot_demote_last_admin",
            )

    from_role = target.role
    target.role = new_role
    await provisioning.schedule_person(db, target)
    await record_role_change(
        db,
        actor=actor,
        target=target,
        from_role=from_role,
        to_role=new_role,
        request=request,
    )


def _to_out(user: User, owner_id: UUID | None) -> TenantUserOut:
    return TenantUserOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        role=user.role,
        last_login_at=user.last_login_at,
        disabled=user.disabled,
        is_owner=owner_id is not None and user.id == owner_id,
        external=user.external,
    )
