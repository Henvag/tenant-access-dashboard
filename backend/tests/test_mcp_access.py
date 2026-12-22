"""MCP write tools that change access: opt-in per token, and always an admin's decision."""

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.ai_tools import requests as ai_requests
from app.auth.rls import set_tenant_rls
from app.mcp import server
from app.models import (
    AccessPolicy,
    AppGrant,
    AuditEventType,
    OAuthClient,
    Tenant,
    User,
)
from test_mcp import _call, _cookie, _events, _seed, _tool, client  # noqa: F401

NEW_TOOLS = ["reactivate_user", "grant_app_access", "remove_app_access"]


async def _token(client: AsyncClient, user: User, *, write=True, tools=NEW_TOOLS) -> str:  # noqa: F811
    response = await client.post(
        "/ai-tools",
        json={"name": "Claude", "can_write": write, "expires_in_days": 30, "allowed_tools": tools},
        cookies=_cookie(user),
    )
    assert response.status_code == 201, response.text
    return response.json()["token"]


async def _add_app(factory, tenant, name="Outline", policy=AccessPolicy.assigned) -> OAuthClient:
    async with factory() as session:
        await set_tenant_rls(session, tenant.id)
        app = OAuthClient(
            tenant_id=tenant.id, name=name, client_id=f"app-{uuid4().hex[:8]}",
            client_secret_hash="x", redirect_uris=["https://outline.example/cb"],
            access_policy=policy,
        )
        session.add(app)
        await session.flush()
        await session.refresh(app)
        await session.commit()
    return app


async def _granted(factory, tenant, app, person) -> bool:
    async with factory() as session:
        await set_tenant_rls(session, tenant.id)
        row = await session.scalar(
            select(AppGrant).where(AppGrant.client_pk == app.id, AppGrant.user_id == person.id)
        )
        return row is not None


async def _ask(client, token, name, **args) -> dict:  # noqa: F811
    return (await _tool(client, token, name, args))["result"]


async def _decide(client, body, admin, decision="approve"):  # noqa: F811
    return await client.post(
        f"/ai-tools/requests/{body['request_id']}/{decision}", cookies=_cookie(admin)
    )


async def _switch(client, admin, person, disabled: bool) -> None:  # noqa: F811
    response = await client.patch(
        f"/users/{person.id}", json={"disabled": disabled}, cookies=_cookie(admin)
    )
    assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_off_until_an_admin_names_them(app_session_factory, client: AsyncClient) -> None:  # noqa: F811
    _tenant, owner, _admin, anna = await _seed(app_session_factory)
    # "All tools" does not include them, and neither does a read-only token that names them.
    for token in (
        await _token(client, owner, tools=None),
        await _token(client, owner, write=False, tools=["list_people", *NEW_TOOLS]),
    ):
        listed = (await _call(client, token, "tools/list")).json()["result"]["tools"]
        assert not {t["name"] for t in listed} & set(NEW_TOOLS)
        for name in NEW_TOOLS:
            refused = await _tool(client, token, name, {"email": anna.email, "app": "Outline"})
            assert refused["error"]["code"] == -32602

    token = await _token(client, owner)
    listed = (await _call(client, token, "tools/list")).json()["result"]["tools"]
    assert [t["name"] for t in listed] == NEW_TOOLS

    shown = (await client.get("/ai-tools", cookies=_cookie(owner))).json()["mcp_tools"]
    assert {t["name"] for t in shown if t["opt_in"]} == set(NEW_TOOLS)


def test_every_tool_states_its_hints() -> None:
    for tool in server.TOOLS:
        hints = tool["annotations"]
        for key in ("readOnlyHint", "destructiveHint", "openWorldHint"):
            assert isinstance(hints[key], bool), (tool["name"], key)
        assert hints["readOnlyHint"] is not bool(tool.get("write"))
    destructive = {t["name"] for t in server.TOOLS if t["annotations"]["destructiveHint"]}
    assert destructive == {"deactivate_user", "remove_app_access"}


@pytest.mark.asyncio
async def test_reactivate(app_session_factory, client: AsyncClient) -> None:  # noqa: F811
    tenant, owner, admin, anna = await _seed(app_session_factory)
    token = await _token(client, owner)
    already = await _ask(client, token, "reactivate_user", email=anna.email)
    assert already["structuredContent"] == {
        "email": anna.email, "status": "active", "changed": False,
    }

    await _switch(client, owner, anna, True)
    body = (await _ask(client, token, "reactivate_user", email=anna.email))["structuredContent"]
    assert body["status"] == "waiting_for_approval" and body["new_request"] is True
    again = (await _ask(client, token, "reactivate_user", email=anna.email))["structuredContent"]
    assert again["request_id"] == body["request_id"] and again["new_request"] is False
    assert await _events(app_session_factory, tenant, AuditEventType.user_enabled) == []

    pending = (await client.get("/ai-tools/requests", cookies=_cookie(admin))).json()
    assert [(r["action"], r["target_email"], r["app_name"], r["target_is_admin"]) for r in pending] == [
        ("reactivate_user", anna.email, None, False)
    ]
    assert (await _decide(client, body, admin)).status_code == 200
    enabled = await _events(app_session_factory, tenant, AuditEventType.user_enabled)
    assert len(enabled) == 1
    assert enabled[0].email == anna.email
    assert enabled[0].details["by"] == admin.email and enabled[0].details["via"] == "Claude"
    async with app_session_factory() as session:
        await set_tenant_rls(session, tenant.id)
        assert (await session.get(User, anna.id)).disabled_at is None


@pytest.mark.asyncio
async def test_grant_and_remove_app_access(app_session_factory, client: AsyncClient) -> None:  # noqa: F811
    tenant, owner, admin, anna = await _seed(app_session_factory)
    outline = await _add_app(app_session_factory, tenant)
    token = await _token(client, owner, tools=[*NEW_TOOLS, "list_my_requests"])

    none = await _ask(client, token, "remove_app_access", email=anna.email, app="Outline")
    assert none["structuredContent"]["status"] == "no_access"

    # By name, in any case, or by client_id: the same request.
    body = (await _ask(client, token, "grant_app_access", email=anna.email, app="outline"))[
        "structuredContent"
    ]
    assert body["status"] == "waiting_for_approval" and body["app"] == "Outline"
    same = await _ask(client, token, "grant_app_access", email=anna.email, app=outline.client_id)
    assert same["structuredContent"]["request_id"] == body["request_id"]
    assert not await _granted(app_session_factory, tenant, outline, anna)
    requested = await _events(app_session_factory, tenant, AuditEventType.ai_action_requested)
    assert requested[0].details == {
        "action": "grant_app_access", "target": anna.email, "app": "Outline", "via": "Claude",
    }

    approved = await _decide(client, body, admin)
    assert approved.status_code == 200, approved.text
    assert approved.json()["app_name"] == "Outline"
    assert await _granted(app_session_factory, tenant, outline, anna)
    granted = await _events(app_session_factory, tenant, AuditEventType.app_access_granted)
    assert [(e.email, e.details) for e in granted] == [
        (anna.email, {"app": "Outline", "by": admin.email, "via": "Claude"})
    ]
    has = await _ask(client, token, "grant_app_access", email=anna.email, app="Outline")
    assert has["structuredContent"]["status"] == "has_access"

    body = (await _ask(client, token, "remove_app_access", email=anna.email, app="Outline"))[
        "structuredContent"
    ]
    assert await _granted(app_session_factory, tenant, outline, anna)
    rejected = await _decide(client, body, admin, "reject")
    assert rejected.status_code == 200
    assert await _granted(app_session_factory, tenant, outline, anna)
    said_no = await _events(app_session_factory, tenant, AuditEventType.ai_action_rejected)
    assert said_no[0].details["app"] == "Outline"

    body = (await _ask(client, token, "remove_app_access", email=anna.email, app="Outline"))[
        "structuredContent"
    ]
    assert (await _decide(client, body, admin)).status_code == 200
    assert not await _granted(app_session_factory, tenant, outline, anna)
    revoked = await _events(app_session_factory, tenant, AuditEventType.app_access_revoked)
    assert revoked[0].details["via"] == "Claude"

    mine = await _ask(client, token, "list_my_requests")
    assert [(r["action"], r["app"], r["status"]) for r in mine["structuredContent"]["requests"]] == [
        ("remove_app_access", "Outline", "approved"),
        ("remove_app_access", "Outline", "rejected"),
        ("grant_app_access", "Outline", "approved"),
    ]


@pytest.mark.asyncio
async def test_what_cannot_be_asked_for(app_session_factory, client: AsyncClient) -> None:  # noqa: F811
    tenant, owner, _admin, anna = await _seed(app_session_factory)  # Grafana is open to everyone
    await _add_app(app_session_factory, tenant, "Vault", AccessPolicy.admins)
    outline = await _add_app(app_session_factory, tenant)
    token = await _token(client, owner)
    for app in ("Grafana", "Vault", "Nope"):
        for name in ("grant_app_access", "remove_app_access"):
            answer = await _ask(client, token, name, email=anna.email, app=app)
            assert answer["isError"] is True, (name, app)
    missing = await _tool(client, token, "grant_app_access", {"email": anna.email})
    assert missing["error"]["code"] == -32602

    twin = await _add_app(app_session_factory, tenant, "OUTLINE")
    unclear = await _ask(client, token, "grant_app_access", email=anna.email, app="Outline")
    assert unclear["isError"] is True
    assert {outline.client_id, twin.client_id} <= set(
        unclear["content"][0]["text"].replace(",", " ").replace(".", " ").split()
    )

    await _switch(client, owner, anna, True)
    off = await _ask(client, token, "grant_app_access", email=anna.email, app=outline.client_id)
    assert off["isError"] is True
    assert (await client.get("/ai-tools/requests", cookies=_cookie(owner))).json() == []


@pytest.mark.asyncio
async def test_checked_again_when_approved(app_session_factory, client: AsyncClient) -> None:  # noqa: F811
    tenant, owner, admin, anna = await _seed(app_session_factory)
    outline = await _add_app(app_session_factory, tenant)
    token = await _token(client, owner)
    body = (await _ask(client, token, "grant_app_access", email=anna.email, app="Outline"))[
        "structuredContent"
    ]
    # Deactivated while the request waited.
    await _switch(client, owner, anna, True)
    late = await _decide(client, body, admin)
    assert (late.status_code, late.json()["detail"]) == (409, "person_deactivated")
    await _switch(client, owner, anna, False)
    # The app stopped using assigned people while the request waited.
    async with app_session_factory() as session:
        await set_tenant_rls(session, tenant.id)
        (await session.get(OAuthClient, outline.id)).access_policy = AccessPolicy.admins
        await session.commit()
    late = await _decide(client, body, admin)
    assert (late.status_code, late.json()["detail"]) == (409, "app_not_assigned")
    assert not await _granted(app_session_factory, tenant, outline, anna)

    # Deleting the app takes its requests with it.
    assert (await client.delete(f"/apps/{outline.id}", cookies=_cookie(owner))).status_code == 204
    assert (await client.get("/ai-tools/requests", cookies=_cookie(owner))).json() == []


@pytest.mark.asyncio
async def test_wait_even_when_approval_is_off(app_session_factory, client: AsyncClient) -> None:  # noqa: F811
    """The setting is about deactivations. These widen access, so they always wait."""
    tenant, owner, _admin, anna = await _seed(app_session_factory)
    outline = await _add_app(app_session_factory, tenant)
    async with app_session_factory() as session:
        (await session.get(Tenant, tenant.id)).ai_approval_required = False
        await session.commit()
    token = await _token(client, owner)
    asked = await _ask(client, token, "grant_app_access", email=anna.email, app="Outline")
    assert asked["structuredContent"]["status"] == "waiting_for_approval"
    assert not await _granted(app_session_factory, tenant, outline, anna)
    await _switch(client, owner, anna, True)
    asked = await _ask(client, token, "reactivate_user", email=anna.email)
    assert asked["structuredContent"]["status"] == "waiting_for_approval"


@pytest.mark.asyncio
async def test_never_reaches_another_company(app_session_factory, client: AsyncClient) -> None:  # noqa: F811
    tenant, owner, _admin, anna = await _seed(app_session_factory)
    other, other_owner, _a, other_anna = await _seed(app_session_factory, "other")
    await _add_app(app_session_factory, tenant)
    theirs = await _add_app(app_session_factory, other, "Secret")
    token = await _token(client, owner)
    for args in (
        {"email": other_anna.email, "app": "Outline"},
        {"email": anna.email, "app": "Secret"},
        {"email": anna.email, "app": theirs.client_id},
    ):
        answer = await _ask(client, token, "grant_app_access", **args)
        assert answer["isError"] is True

    body = (await _ask(client, token, "grant_app_access", email=anna.email, app="Outline"))[
        "structuredContent"
    ]
    assert (await _decide(client, body, other_owner)).status_code == 404
    swept = await client.post(
        "/ai-tools/requests/approve-all",
        json={"ids": [body["request_id"]]},
        cookies=_cookie(other_owner),
    )
    assert swept.json() == {"done": 0, "failed": []}


@pytest.mark.asyncio
async def test_queue_has_a_ceiling(app_session_factory, client: AsyncClient, monkeypatch) -> None:  # noqa: F811
    tenant, owner, admin, anna = await _seed(app_session_factory)
    await _add_app(app_session_factory, tenant)
    monkeypatch.setattr(ai_requests, "MAX_OPEN", 1)
    token = await _token(client, owner)
    first = await _ask(client, token, "grant_app_access", email=anna.email, app="Outline")
    assert first["isError"] is False
    full = await _ask(client, token, "grant_app_access", email=admin.email, app="Outline")
    assert full["isError"] is True and "Too many requests" in full["content"][0]["text"]
    # Asking for the one already waiting still answers.
    again = await _ask(client, token, "grant_app_access", email=anna.email, app="Outline")
    assert again["structuredContent"]["new_request"] is False
