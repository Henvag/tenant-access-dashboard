"""Read tools for looking closer: one person, an access review, offboarding, AI requests,
and the audit chain.

All of them only read. They run inside the token's company (RLS is already scoped by
app/ai_tools/tokens.py) and filter on tenant_id as well. Their output goes through
app/mcp/safe.py like every other tool's.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from starlette.requests import Request

from app.ai_tools.requests import open_request_for, request_state
from app.ai_tools.tokens import ToolCaller
from app.auth.audit_chain import verify_chain
from app.billing.plans import retention_cutoff
from app.demo import is_demo_tenant
from app.mcp.common import ParamsError, ToolError, int_arg, local_time, str_arg
from app.models import (
    AccessPolicy,
    AiToolRequest,
    AiToolToken,
    AppAccount,
    AppGrant,
    AuditEvent,
    AuditEventType,
    OAuthClient,
    PendingAppGrant,
    Tenant,
    User,
    UserRole,
)
from app.oauth.logout import apps_for_person

READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}
LIST_MAX = 200
PERSON_EVENTS = 10
REVIEW_PEOPLE_MAX = 2000
# App accounts that may still let a deactivated person in.
OPEN_ACCOUNT = ("active", "invited", "pending", "failed")

# What each per-app offboarding result means, in plain words for the model.
OFFBOARD_RESULTS = {
    "logged_out": "signed out",
    "suspended": "account suspended",
    "already_suspended": "account was already suspended",
    "no_account": "had no account there",
    "failed": "sign-out failed, check by hand",
    "not_supported": "app has no sign-out; its own session runs out by itself",
}
NEEDS_HAND = {"failed", "not_supported"}


TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_person",
        "title": "Look up a person",
        "description": (
            "Everything about one person: role, whether they are active, last sign-in, which "
            "apps they can open and why, their accounts in connected apps, any open request to "
            "deactivate them, and their latest audit events."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"email": {"type": "string", "description": "The person's email."}},
            "required": ["email"],
            "additionalProperties": False,
        },
        "annotations": {"title": "Look up a person", **READ_ONLY},
    },
    {
        "name": "access_review",
        "title": "Access review",
        "description": (
            "A review of who has access, for a monthly check: everyone with admin rights, "
            "active people who have not signed in for a while, deactivated people who still "
            "have an account in a connected app, app access waiting for people who never "
            "joined, and the AI tools connected to the company."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "inactive_days": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 365,
                    "description": "Count someone as inactive after this many days without a sign-in. Default 30.",
                },
            },
            "additionalProperties": False,
        },
        "annotations": {"title": "Access review", **READ_ONLY},
    },
    {
        "name": "offboarding_status",
        "title": "Offboarding status",
        "description": (
            "For a deactivated person: when and by whom, what happened in each app (signed "
            "out, suspended, failed), their accounts in connected apps, and what still needs "
            "checking by hand."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"email": {"type": "string", "description": "The person's email."}},
            "required": ["email"],
            "additionalProperties": False,
        },
        "annotations": {"title": "Offboarding status", **READ_ONLY},
    },
    {
        "name": "list_my_requests",
        "title": "List my AI requests",
        "description": (
            "Requests the token's admin has made through AI tools (such as deactivating a "
            "person or giving access to an app), newest first, and whether each is waiting, "
            "approved, rejected or expired."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["all", "pending", "approved", "rejected", "expired"],
                    "description": "Default all.",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 100,
                    "description": "How many. Default 20.",
                },
            },
            "additionalProperties": False,
        },
        "annotations": {"title": "List my AI requests", **READ_ONLY},
    },
    {
        "name": "check_audit_chain",
        "title": "Check the audit log for changes",
        "description": (
            "Check that no audit event has been changed or removed since it was written. Each "
            "event is sealed with a hash of the one before it, and this walks the whole chain."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"title": "Check the audit log for changes", **READ_ONLY},
    },
]


async def _owner_id(db: AsyncSession, caller: ToolCaller):
    return await db.scalar(select(Tenant.owner_user_id).where(Tenant.id == caller.user.tenant_id))


async def _person(db: AsyncSession, caller: ToolCaller, args: dict) -> User:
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


def _role(person: User, owner_id) -> str:
    return "owner" if owner_id is not None and person.id == owner_id else person.role.value


async def _accounts(db: AsyncSession, caller: ToolCaller, user_ids: list) -> list[tuple]:
    if not user_ids:
        return []
    return list(
        (
            await db.execute(
                select(AppAccount, OAuthClient.name)
                .join(OAuthClient, OAuthClient.id == AppAccount.client_pk)
                .where(
                    AppAccount.tenant_id == caller.user.tenant_id,
                    AppAccount.user_id.in_(user_ids),
                )
                .order_by(OAuthClient.name)
            )
        ).all()
    )


def _account_out(account: AppAccount, app_name: str) -> dict:
    return {
        "app": app_name,
        "status": account.status,
        "error": account.last_error,
        "last_synced": local_time(account.synced_at),
    }


async def get_person(db: AsyncSession, caller: ToolCaller, args: dict, request: Request) -> dict:
    person = await _person(db, caller, args)
    owner_id = await _owner_id(db, caller)
    apps = await apps_for_person(db, person)
    accounts = await _accounts(db, caller, [person.id])
    open_request = await open_request_for(db, caller.user.tenant_id, person)
    events = (
        await db.scalars(
            select(AuditEvent)
            .where(
                AuditEvent.tenant_id == caller.user.tenant_id,
                AuditEvent.user_id == person.id,
                AuditEvent.created_at >= retention_cutoff(caller.tenant),
            )
            .order_by(AuditEvent.created_at.desc())
            .limit(PERSON_EVENTS)
        )
    ).all()
    active = person.disabled_at is None
    return {
        "email": person.email,
        "name": person.display_name,
        "role": _role(person, owner_id),
        "outside_admin": bool(person.external),
        "status": "active" if active else "deactivated",
        "deactivated_at": local_time(person.disabled_at),
        "last_sign_in": local_time(person.last_login_at),
        "sign_in_blocked": not active,
        "apps": [
            {
                "app": app.client.name,
                "has_access": app.has_access,
                "who_can_open": app.client.access_policy.value,
                "last_used": local_time(app.last_used_at),
                "can_sign_out": app.can_log_out,
            }
            for app in apps
        ],
        "app_accounts": [_account_out(account, name) for account, name in accounts],
        "open_deactivation_request": (
            {
                "requested_at": local_time(open_request.created_at),
                "expires": local_time(open_request.expires_at),
                "via": open_request.token_name,
            }
            if open_request is not None
            else None
        ),
        "recent_events": [
            {
                "time": local_time(row.created_at),
                "event": row.event_type.value,
                "app": (row.details or {}).get("app") if isinstance(row.details, dict) else None,
                "ip_address": row.ip_address,
            }
            for row in events
        ],
    }


async def access_review(db: AsyncSession, caller: ToolCaller, args: dict, request: Request) -> dict:
    days = int_arg(args, "inactive_days", default=30, low=1, high=365)
    tenant_id = caller.user.tenant_id
    now = datetime.now(UTC)
    inactive_before = now - timedelta(days=days)
    owner_id = await _owner_id(db, caller)

    people = (
        await db.scalars(
            select(User).where(User.tenant_id == tenant_id).order_by(User.email).limit(REVIEW_PEOPLE_MAX)
        )
    ).all()
    clients = (
        await db.scalars(
            select(OAuthClient).where(
                OAuthClient.tenant_id == tenant_id, OAuthClient.disabled_at.is_(None)
            )
        )
    ).all()
    names = {c.id: c.name for c in clients}
    grants = set(
        (
            await db.execute(
                select(AppGrant.user_id, AppGrant.client_pk).where(AppGrant.tenant_id == tenant_id)
            )
        ).all()
    )

    def app_count(person: User) -> int:
        count = 0
        for client in clients:
            if client.access_policy == AccessPolicy.everyone:
                count += 1
            elif client.access_policy == AccessPolicy.admins:
                count += person.role == UserRole.admin
            elif (person.id, client.id) in grants:
                count += 1
        return count

    active = [p for p in people if p.disabled_at is None]
    admins = [
        {
            "email": p.email,
            "name": p.display_name,
            "role": _role(p, owner_id),
            "outside_admin": bool(p.external),
            "last_sign_in": local_time(p.last_login_at),
        }
        for p in active
        if p.role == UserRole.admin
    ]
    inactive = [
        {
            "email": p.email,
            "name": p.display_name,
            "role": _role(p, owner_id),
            "last_sign_in": local_time(p.last_login_at),
            "never_signed_in": p.last_login_at is None,
            "apps_with_access": app_count(p),
        }
        for p in active
        if p.last_login_at is None or p.last_login_at < inactive_before
    ]

    deactivated_ids = [p.id for p in people if p.disabled_at is not None]
    by_id = {p.id: p for p in people}
    left_open = [
        {"email": by_id[account.user_id].email, **_account_out(account, name)}
        for account, name in await _accounts(db, caller, deactivated_ids)
        if account.status in OPEN_ACCOUNT
    ]

    waiting = (
        await db.scalars(
            select(PendingAppGrant)
            .where(PendingAppGrant.tenant_id == tenant_id)
            .order_by(PendingAppGrant.created_at)
        )
    ).all()
    waiting_grants = [
        {"email": row.email, "app": names.get(row.client_pk), "granted_at": local_time(row.created_at)}
        for row in waiting
        if row.client_pk in names
    ]

    tokens = (
        await db.scalars(
            select(AiToolToken)
            .where(
                AiToolToken.tenant_id == tenant_id,
                AiToolToken.revoked_at.is_(None),
                AiToolToken.expires_at > now,
            )
            .options(selectinload(AiToolToken.user))
            .order_by(AiToolToken.created_at)
        )
    ).all()
    ai_tools = [
        {
            "name": row.name,
            "owner": row.user.email if row.user else None,
            "access": "read and write" if row.can_write else "read only",
            "signed_in": row.client_id is not None,
            "last_used": local_time(row.last_used_at),
            "expires": local_time(row.expires_at),
        }
        for row in tokens
    ]

    return {
        "inactive_days": days,
        "summary": {
            "active_people": len(active),
            "deactivated_people": len(deactivated_ids),
            "admins": len(admins),
            "inactive_people": len(inactive),
            "deactivated_with_open_accounts": len(left_open),
            "access_waiting_for_people": len(waiting_grants),
            "ai_tools": len(ai_tools),
        },
        "admins": admins[:LIST_MAX],
        "inactive_people": inactive[:LIST_MAX],
        "deactivated_with_open_accounts": left_open[:LIST_MAX],
        "access_waiting_for_people": waiting_grants[:LIST_MAX],
        "ai_tools": ai_tools[:LIST_MAX],
    }


async def offboarding_status(
    db: AsyncSession, caller: ToolCaller, args: dict, request: Request
) -> dict:
    person = await _person(db, caller, args)
    if person.disabled_at is None:
        return {
            "email": person.email,
            "status": "active",
            "note": "This person is active, so there is no offboarding to report.",
        }
    event = await db.scalar(
        select(AuditEvent)
        .where(
            AuditEvent.tenant_id == caller.user.tenant_id,
            AuditEvent.user_id == person.id,
            AuditEvent.event_type == AuditEventType.user_disabled,
        )
        .order_by(AuditEvent.created_at.desc())
        .limit(1)
    )
    details = event.details if event is not None and isinstance(event.details, dict) else {}
    apps = []
    for item in details.get("apps") or []:
        if not isinstance(item, dict):
            continue
        result = str(item.get("result") or "")
        apps.append(
            {
                "app": item.get("app"),
                "result": result,
                "meaning": OFFBOARD_RESULTS.get(result, result),
            }
        )
    accounts = await _accounts(db, caller, [person.id])
    tokens_left = await db.scalar(
        select(func.count())
        .select_from(AiToolToken)
        .where(
            AiToolToken.tenant_id == caller.user.tenant_id,
            AiToolToken.user_id == person.id,
            AiToolToken.revoked_at.is_(None),
            AiToolToken.expires_at > datetime.now(UTC),
        )
    )
    check_by_hand = sorted(
        {str(a["app"]) for a in apps if a["result"] in NEEDS_HAND and a["app"]}
        | {name for account, name in accounts if account.status in OPEN_ACCOUNT}
    )
    return {
        "email": person.email,
        "status": "deactivated",
        "sign_in_blocked": True,
        "deactivated_at": local_time(person.disabled_at),
        "deactivated_by": details.get("by"),
        "via": details.get("via"),
        "apps": apps,
        "app_accounts": [_account_out(account, name) for account, name in accounts],
        "ai_tools_still_active": int(tokens_left or 0),
        "check_by_hand": check_by_hand,
        "done": not check_by_hand and not tokens_left,
    }


async def list_my_requests(
    db: AsyncSession, caller: ToolCaller, args: dict, request: Request
) -> dict:
    wanted = str_arg(args, "status") or "all"
    if wanted not in ("all", "pending", "approved", "rejected", "expired"):
        raise ParamsError("status must be all, pending, approved, rejected or expired")
    limit = int_arg(args, "limit", default=20, low=1, high=100)
    now = datetime.now(UTC)
    query = (
        select(AiToolRequest)
        .where(
            AiToolRequest.tenant_id == caller.user.tenant_id,
            AiToolRequest.requested_by_id == caller.user.id,
        )
        .options(
            selectinload(AiToolRequest.target),
            selectinload(AiToolRequest.app),
            selectinload(AiToolRequest.decided_by),
        )
        .order_by(AiToolRequest.created_at.desc())
    )
    if wanted in ("approved", "rejected"):
        query = query.where(AiToolRequest.status == wanted)
    elif wanted == "pending":
        query = query.where(AiToolRequest.status == "pending", AiToolRequest.expires_at > now)
    elif wanted == "expired":
        query = query.where(AiToolRequest.status == "pending", AiToolRequest.expires_at <= now)
    rows = (await db.scalars(query.limit(limit))).all()
    requests = [
        {
            "action": row.action,
            "email": row.target.email if row.target else None,
            "app": row.app.name if row.app else None,
            "status": request_state(row, now),
            "requested_at": local_time(row.created_at),
            "expires": local_time(row.expires_at),
            "decided_at": local_time(row.decided_at),
            "decided_by": row.decided_by.email if row.decided_by else None,
            "via": row.token_name,
        }
        for row in rows
    ]
    return {"count": len(requests), "requests": requests}


async def check_audit_chain(
    db: AsyncSession, caller: ToolCaller, args: dict, request: Request
) -> dict:
    if is_demo_tenant(caller.user.tenant_id):
        return {"ok": True, "checked_events": 0, "meaning": "The demo company's log is not sealed."}
    result = await verify_chain(db, caller.user.tenant_id)
    if result["ok"]:
        meaning = "No sealed event has been changed or removed."
    elif result["problem"] == "missing":
        meaning = f"Event number {result['broken_at']} in the chain is missing."
    else:
        meaning = f"Event number {result['broken_at']} in the chain has been changed."
    return {
        "ok": result["ok"],
        "checked_events": result["checked"],
        "deleted_on_schedule_through_event": result["pruned_through"] or None,
        "problem": result["problem"],
        "broken_at_event": result["broken_at"],
        "events_outside_chain": result["unsealed"],
        "meaning": meaning,
    }


HANDLERS = {
    "get_person": get_person,
    "access_review": access_review,
    "offboarding_status": offboarding_status,
    "list_my_requests": list_my_requests,
    "check_audit_chain": check_audit_chain,
}
