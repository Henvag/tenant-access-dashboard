"""Write tools that change access: reactivate a person, give or remove access to an app.

None of them changes anything by itself. Each makes a request that an admin approves in
the dashboard (app/ai_tools/requests.py), also in a company that has turned approval off:
that setting is only about deactivating people, and most of these widen access. They are
opt-in per token (OPT_IN_TOOLS in app/mcp/server.py).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from app.ai_tools.requests import (
    GRANT_APP,
    REACTIVATE,
    REMOVE_APP,
    REQUEST_HOURS,
    QueueFull,
    ask_for_approval,
)
from app.ai_tools.tokens import ToolCaller
from app.config import settings
from app.mcp.common import ToolError, local_time, str_arg
from app.models import AccessPolicy, AppGrant, OAuthClient, User

_WAITS = (
    "This only makes a request: nothing changes until an admin approves it under AI tools in "
    f"the dashboard, within {REQUEST_HOURS} hours (status waiting_for_approval). "
    "Needs a read and write token with this tool switched on."
)
_EMAIL_ARG = {"type": "string", "description": "The person's email."}
_APP_ARG = {"type": "string", "description": "The app's name or client_id, from list_apps."}


def _tool(
    name: str, title: str, description: str, *, app: bool, destructive: bool
) -> dict[str, Any]:
    properties = {"email": _EMAIL_ARG, **({"app": _APP_ARG} if app else {})}
    return {
        "name": name,
        "title": title,
        "description": f"{description} {_WAITS}",
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
        "annotations": {
            "title": title,
            "readOnlyHint": False,
            "destructiveHint": destructive,
            "idempotentHint": True,
            # Approval can create, switch on or suspend the person's account in a connected app.
            "openWorldHint": True,
        },
        "write": True,
    }


TOOLS: list[dict[str, Any]] = [
    _tool(
        REACTIVATE,
        "Reactivate a person",
        "Ask to switch a deactivated person back on. They can sign in again with the role and "
        "app access they had, and their accounts in connected apps are switched back on. "
        "AI tool tokens they had stay revoked.",
        app=False,
        destructive=False,
    ),
    _tool(
        GRANT_APP,
        "Give access to an app",
        "Ask to give a person access to one app. Only for apps open to assigned people "
        "(who_can_open is assigned), and only for active people who have joined the company.",
        app=True,
        destructive=False,
    ),
    _tool(
        REMOVE_APP,
        "Remove access to an app",
        "Ask to remove a person's access to one app. Only for apps open to assigned people "
        "(who_can_open is assigned). It blocks the next sign-in to that app; a session "
        "already open there can last until it runs out.",
        app=True,
        destructive=True,
    ),
]


def approve_url() -> str:
    return f"{settings.public_origin.rstrip('/')}/?view=ai-tools"


async def find_person(db: AsyncSession, caller: ToolCaller, args: dict) -> User:
    email = str_arg(args, "email", required=True)
    assert email is not None
    person = await db.scalar(
        select(User).where(
            User.tenant_id == caller.user.tenant_id, func.lower(User.email) == email.lower()
        )
    )
    if person is None:
        raise ToolError("No one with that email in this company.")
    return person


async def request_approval(
    db: AsyncSession,
    caller: ToolCaller,
    *,
    action: str,
    target: User,
    request: Request,
    app: OAuthClient | None = None,
) -> dict:
    """Put the action in the queue and describe the waiting request to the model."""
    try:
        row, created = await ask_for_approval(
            db,
            action=action,
            token=caller.token,
            actor=caller.user,
            target=target,
            request=request,
            app=app,
        )
    except QueueFull as exc:
        raise ToolError(
            "Too many requests are already waiting. An admin must approve or reject some first."
        ) from exc
    return {
        "email": target.email,
        **({"app": app.name} if app else {}),
        "status": "waiting_for_approval",
        "changed": False,
        "new_request": created,
        "request_id": str(row.id),
        "expires": local_time(row.expires_at),
        "approve_at": approve_url(),
        "next_step": "An admin must approve this under AI tools in the Tenant Access dashboard.",
    }


async def _find_app(db: AsyncSession, caller: ToolCaller, args: dict) -> OAuthClient:
    wanted = str_arg(args, "app", required=True)
    assert wanted is not None
    apps = (
        await db.scalars(
            select(OAuthClient)
            .where(
                OAuthClient.tenant_id == caller.user.tenant_id,
                or_(
                    OAuthClient.client_id == wanted,
                    func.lower(OAuthClient.name) == wanted.lower(),
                ),
            )
            .order_by(OAuthClient.client_id)
        )
    ).all()
    exact = [app for app in apps if app.client_id == wanted]
    if exact:
        return exact[0]
    if not apps:
        raise ToolError("No app with that name. Use list_apps to see the apps.")
    if len(apps) > 1:
        ids = ", ".join(app.client_id for app in apps)
        raise ToolError(f"More than one app has that name. Use its client_id instead: {ids}.")
    return apps[0]


async def _assigned_app(db: AsyncSession, caller: ToolCaller, args: dict) -> OAuthClient:
    app = await _find_app(db, caller, args)
    if app.access_policy == AccessPolicy.everyone:
        raise ToolError(
            "Everyone in the company can open this app, so access is not given per person. "
            "An admin can change who can open it in the dashboard."
        )
    if app.access_policy == AccessPolicy.admins:
        raise ToolError(
            "Only admins can open this app, so access is not given per person. "
            "An admin can change who can open it in the dashboard."
        )
    return app


async def _has_grant(db: AsyncSession, app: OAuthClient, person: User) -> bool:
    return (
        await db.scalar(
            select(AppGrant.id).where(AppGrant.client_pk == app.id, AppGrant.user_id == person.id)
        )
    ) is not None


async def reactivate_user(
    db: AsyncSession, caller: ToolCaller, args: dict, request: Request
) -> dict:
    person = await find_person(db, caller, args)
    if person.disabled_at is None:
        return {"email": person.email, "status": "active", "changed": False}
    return await request_approval(
        db, caller, action=REACTIVATE, target=person, request=request
    )


async def grant_app_access(
    db: AsyncSession, caller: ToolCaller, args: dict, request: Request
) -> dict:
    person = await find_person(db, caller, args)
    app = await _assigned_app(db, caller, args)
    if person.disabled_at is not None:
        raise ToolError("This person is deactivated. They must be reactivated first.")
    if await _has_grant(db, app, person):
        return {"email": person.email, "app": app.name, "status": "has_access", "changed": False}
    return await request_approval(
        db, caller, action=GRANT_APP, target=person, app=app, request=request
    )


async def remove_app_access(
    db: AsyncSession, caller: ToolCaller, args: dict, request: Request
) -> dict:
    person = await find_person(db, caller, args)
    app = await _assigned_app(db, caller, args)
    if not await _has_grant(db, app, person):
        return {"email": person.email, "app": app.name, "status": "no_access", "changed": False}
    return await request_approval(
        db, caller, action=REMOVE_APP, target=person, app=app, request=request
    )


HANDLERS = {
    REACTIVATE: reactivate_user,
    GRANT_APP: grant_app_access,
    REMOVE_APP: remove_app_access,
}
