"""OAuth for the MCP server: discovery, client registration, consent, tokens, refresh."""

import base64
import hashlib
import json
import re
import secrets
from collections.abc import AsyncIterator
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from itsdangerous import TimestampSigner
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import main
from app.auth.rls import set_tenant_rls
from app.config import settings
from app.db import get_db
from app.mcp.oauth import redirect_kind, register_limiter
from app.mcp.server import mcp_limiter
from app.models import IdentityProvider, Tenant, User, UserRole
from app.rate_limit import token_limiter
from app.security_headers import csp_hash

REDIRECT = "https://claude.ai/api/mcp/auth_callback"


def _session_value(user: User) -> str:
    payload = {"user_id": str(user.id), "tenant_id": str(user.tenant_id), "role": user.role.value}
    data = base64.b64encode(json.dumps(payload).encode())
    return TimestampSigner(settings.session_secret).sign(data).decode()


@pytest.fixture
async def client(app_session_factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncClient]:
    async def override_db() -> AsyncIterator[AsyncSession]:
        async with app_session_factory() as session:
            yield session

    for limiter in (mcp_limiter, register_limiter, token_limiter):
        limiter.reset()
    main.app.dependency_overrides[get_db] = override_db
    async with AsyncClient(
        transport=ASGITransport(app=main.app), base_url="http://testserver"
    ) as http:
        yield http
    main.app.dependency_overrides.clear()


async def _seed(factory) -> tuple[Tenant, User, User]:
    suffix = uuid4().hex[:8]
    domain = f"oauth-{suffix}.no"
    async with factory() as session:
        tenant = Tenant(name=f"Fjord {suffix}", workspace_domain=domain)
        session.add(tenant)
        await session.commit()
        await session.refresh(tenant)
    async with factory() as session:
        await set_tenant_rls(session, tenant.id)
        owner = User(
            tenant_id=tenant.id, email=f"owner@{domain}", idp=IdentityProvider.google,
            oidc_sub=f"o-{suffix}", role=UserRole.admin,
        )
        member = User(
            tenant_id=tenant.id, email=f"member@{domain}", idp=IdentityProvider.google,
            oidc_sub=f"m-{suffix}", role=UserRole.user,
        )
        session.add_all([owner, member])
        await session.flush()
        (await session.get(Tenant, tenant.id)).owner_user_id = owner.id
        await session.refresh(owner)
        await session.refresh(member)
        await session.commit()
    return tenant, owner, member


def _sign_in(client: AsyncClient, user: User) -> None:
    client.cookies.clear()
    client.cookies.set("session", _session_value(user))


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    return verifier, challenge.decode()


async def _register(client: AsyncClient, **extra) -> dict:
    body = {"client_name": "Claude", "redirect_uris": [REDIRECT], **extra}
    response = await client.post("/oauth/register", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def _authorize(client: AsyncClient, client_id: str, challenge: str, scope: str = "workspace:read"):
    return await client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": REDIRECT,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "xyz",
            "scope": scope,
            "resource": "http://localhost:5173/mcp",
        },
    )


async def _connect(client: AsyncClient, user: User, *, access: str = "read") -> tuple[dict, dict]:
    """Register, sign in, consent and swap the code. Returns (client, token response)."""
    registered = await _register(client)
    verifier, challenge = _pkce()
    _sign_in(client, user)
    page = await _authorize(client, registered["client_id"], challenge)
    assert page.status_code == 200, page.text
    nonce = re.search(r'name="nonce" value="([^"]+)"', page.text).group(1)
    back = await client.post(
        "/oauth/mcp/consent", data={"nonce": nonce, "access": access, "decision": "allow"}
    )
    assert back.status_code == 302
    location = urlsplit(back.headers["location"])
    params = parse_qs(location.query)
    assert f"{location.scheme}://{location.netloc}{location.path}" == REDIRECT
    assert params["state"] == ["xyz"] and params["iss"]
    tokens = await client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": params["code"][0],
            "redirect_uri": REDIRECT,
            "code_verifier": verifier,
            "client_id": registered["client_id"],
            "resource": "http://localhost:5173/mcp",
        },
    )
    assert tokens.status_code == 200, tokens.text
    return registered, tokens.json() | {"_code": params["code"][0], "_verifier": verifier}


async def _mcp(client: AsyncClient, token: str, method: str = "tools/list"):
    return await client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method},
        headers={"Authorization": f"Bearer {token}"},
    )


@pytest.mark.asyncio
async def test_discovery_and_challenge(client: AsyncClient) -> None:
    challenge = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert challenge.status_code == 401
    header = challenge.headers["www-authenticate"]
    assert 'resource_metadata="http://localhost:5173/.well-known/oauth-protected-resource/mcp"' in header

    resource = (await client.get("/.well-known/oauth-protected-resource/mcp")).json()
    assert resource["resource"].endswith("/mcp")
    server = (await client.get("/.well-known/oauth-authorization-server")).json()
    assert server["issuer"] == resource["authorization_servers"][0]
    assert server["registration_endpoint"].endswith("/oauth/register")
    assert "refresh_token" in server["grant_types_supported"]
    assert server["code_challenge_methods_supported"] == ["S256"]
    oidc = (await client.get("/.well-known/openid-configuration")).json()
    assert oidc["registration_endpoint"] == server["registration_endpoint"]


@pytest.mark.asyncio
async def test_registration_checks_redirects(client: AsyncClient) -> None:
    public = await _register(client)
    assert public["client_id"].startswith("mcp_") and "client_secret" not in public
    local = await _register(client, redirect_uris=["http://localhost:33418/callback"])
    assert local["redirect_uris"] == ["http://localhost:33418/callback"]
    confidential = await _register(client, token_endpoint_auth_method="client_secret_post")
    assert confidential["client_secret"]
    for bad in (["http://evil.example/cb"], ["javascript:alert(1)"], [], ["https://x.example/#f"]):
        response = await client.post("/oauth/register", json={"redirect_uris": bad})
        assert response.status_code == 400, bad


@pytest.mark.asyncio
async def test_signed_out_person_is_sent_to_sign_in(client: AsyncClient) -> None:
    registered = await _register(client)
    _verifier, challenge = _pkce()
    response = await _authorize(client, registered["client_id"], challenge)
    assert response.status_code == 302
    assert "continue=Claude" in response.headers["location"]


@pytest.mark.asyncio
async def test_unregistered_redirect_is_never_followed(client: AsyncClient, app_session_factory) -> None:
    _tenant, owner, _member = await _seed(app_session_factory)
    registered = await _register(client)
    _sign_in(client, owner)
    response = await client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": registered["client_id"],
            "redirect_uri": "https://evil.example/cb",
            "code_challenge": _pkce()[1],
            "code_challenge_method": "S256",
        },
    )
    assert response.status_code == 400
    assert "evil.example" not in response.headers.get("location", "")


@pytest.mark.asyncio
async def test_members_cannot_consent(client: AsyncClient, app_session_factory) -> None:
    _tenant, _owner, member = await _seed(app_session_factory)
    registered = await _register(client)
    _sign_in(client, member)
    page = await _authorize(client, registered["client_id"], _pkce()[1])
    assert page.status_code == 403
    assert 'name="nonce"' not in page.text


@pytest.mark.asyncio
async def test_full_flow_refresh_and_revoke(client: AsyncClient, app_session_factory) -> None:
    tenant, owner, _member = await _seed(app_session_factory)
    registered, tokens = await _connect(client, owner)
    assert tokens["token_type"] == "Bearer"
    assert tokens["scope"] == "workspace:read"
    assert tokens["access_token"].startswith(f"ta_{tenant.id.hex}_")
    assert tokens["refresh_token"].startswith(f"tar_{tenant.id.hex}_")

    tools = (await _mcp(client, tokens["access_token"])).json()["result"]["tools"]
    assert "deactivate_user" not in {t["name"] for t in tools}

    # The code works once.
    again = await client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": tokens["_code"],
            "redirect_uri": REDIRECT,
            "code_verifier": tokens["_verifier"],
            "client_id": registered["client_id"],
        },
    )
    assert again.status_code == 400

    refreshed = await client.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
            "client_id": registered["client_id"],
        },
    )
    assert refreshed.status_code == 200, refreshed.text
    fresh = refreshed.json()
    assert (await _mcp(client, tokens["access_token"])).status_code == 401
    assert (await _mcp(client, fresh["access_token"])).status_code == 200
    reused = await client.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
            "client_id": registered["client_id"],
        },
    )
    assert reused.status_code == 400

    listed = (await client.get("/ai-tools")).json()["tools"]
    assert len(listed) == 1 and listed[0]["via_oauth"] is True and listed[0]["name"] == "Claude"
    assert (await client.delete(f"/ai-tools/{listed[0]['id']}")).status_code == 204
    assert (await _mcp(client, fresh["access_token"])).status_code == 401
    dead = await client.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": fresh["refresh_token"],
            "client_id": registered["client_id"],
        },
    )
    assert dead.status_code == 400


@pytest.mark.asyncio
async def test_write_access_and_wrong_verifier(client: AsyncClient, app_session_factory) -> None:
    _tenant, owner, _member = await _seed(app_session_factory)
    _registered, tokens = await _connect(client, owner, access="write")
    assert tokens["scope"] == "workspace:read workspace:write"
    tools = (await _mcp(client, tokens["access_token"])).json()["result"]["tools"]
    assert "deactivate_user" in {t["name"] for t in tools}

    registered = await _register(client)
    _verifier, challenge = _pkce()
    page = await _authorize(client, registered["client_id"], challenge)
    nonce = re.search(r'name="nonce" value="([^"]+)"', page.text).group(1)
    back = await client.post("/oauth/mcp/consent", data={"nonce": nonce, "decision": "allow"})
    code = parse_qs(urlsplit(back.headers["location"]).query)["code"][0]
    wrong = await client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT,
            "code_verifier": secrets.token_urlsafe(48),
            "client_id": registered["client_id"],
        },
    )
    assert wrong.status_code == 400


@pytest.mark.asyncio
async def test_cancel_and_stale_nonce(client: AsyncClient, app_session_factory) -> None:
    _tenant, owner, _member = await _seed(app_session_factory)
    registered = await _register(client)
    _sign_in(client, owner)
    page = await _authorize(client, registered["client_id"], _pkce()[1])
    nonce = re.search(r'name="nonce" value="([^"]+)"', page.text).group(1)
    forged = await client.post("/oauth/mcp/consent", data={"nonce": "nope", "decision": "allow"})
    assert forged.status_code == 400
    # The nonce is single-use, even after a failed attempt.
    late = await client.post("/oauth/mcp/consent", data={"nonce": nonce, "decision": "allow"})
    assert late.status_code == 400

    page = await _authorize(client, registered["client_id"], _pkce()[1])
    nonce = re.search(r'name="nonce" value="([^"]+)"', page.text).group(1)
    cancelled = await client.post("/oauth/mcp/consent", data={"nonce": nonce, "decision": "cancel"})
    assert cancelled.status_code == 302
    assert parse_qs(urlsplit(cancelled.headers["location"]).query)["error"] == ["access_denied"]


@pytest.mark.asyncio
async def test_deactivating_the_owner_ends_the_connection(client: AsyncClient, app_session_factory) -> None:
    tenant, owner, _member = await _seed(app_session_factory)
    async with app_session_factory() as session:
        await set_tenant_rls(session, tenant.id)
        second = User(
            tenant_id=tenant.id, email=f"second@{tenant.workspace_domain}",
            idp=IdentityProvider.google, oidc_sub=uuid4().hex, role=UserRole.admin,
        )
        session.add(second)
        await session.flush()
        await session.refresh(second)
        await session.commit()
    registered, tokens = await _connect(client, second)
    _sign_in(client, owner)
    response = await client.patch(f"/users/{second.id}", json={"disabled": True})
    assert response.status_code == 200, response.text
    assert (await _mcp(client, tokens["access_token"])).status_code == 401
    refresh = await client.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
            "client_id": registered["client_id"],
        },
    )
    assert refresh.status_code == 400


async def test_openai_apps_challenge(client, monkeypatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "openai_apps_challenge", "")
    assert (await client.get("/.well-known/openai-apps-challenge")).status_code == 404
    monkeypatch.setattr(settings, "openai_apps_challenge", " tok_123\n")
    response = await client.get("/.well-known/openai-apps-challenge")
    assert response.status_code == 200
    assert response.text == "tok_123"
    assert response.headers["content-type"].startswith("text/plain")


def test_which_addresses_are_known() -> None:
    known = [
        "https://claude.ai/api/mcp/auth_callback",
        "https://claude.com/api/mcp/auth_callback",
        "https://chatgpt.com/connector_platform_oauth_redirect",
        "https://chatgpt.com/connector/oauth/abc_123-X",
        "https://www.cursor.com/agents/mcp/oauth/callback",
    ]
    assert {redirect_kind(uri) for uri in known} == {"known"}
    for uri in ("http://localhost:3118/callback", "http://127.0.0.1:33418/", "http://[::1]:1/cb"):
        assert redirect_kind(uri) == "local"
    for uri in (
        "https://claude.ai.evil.example/api/mcp/auth_callback",
        "https://evil.example/claude.ai/api/mcp/auth_callback",
        "https://claude.ai/public/artifacts/1",
        "https://claude.ai:8443/api/mcp/auth_callback",
        "https://claude.ai/api/mcp/auth_callback?next=https://evil.example",
        "https://chatgpt.com/connector/oauth/../../share/x",
        "https://chatgpt.com/connector/oauth/",
        "http://claude.ai/api/mcp/auth_callback",
    ):
        assert redirect_kind(uri) == "unknown", uri


@pytest.mark.asyncio
async def test_addresses_that_read_two_ways_are_refused(client: AsyncClient) -> None:
    for bad in (
        "https://evil.example\\@claude.ai/api/mcp/auth_callback",
        "https://claude.ai@evil.example/cb",
        "https://claude.ai%2eevil.example/cb",
        "https://cl\u0430ude.ai/api/mcp/auth_callback",
        "https://evil.example/\tcb",
        "https:/evil.example/cb",
        "https://evil.example:99999/cb",
    ):
        response = await client.post("/oauth/register", json={"redirect_uris": [bad]})
        assert response.status_code == 400, bad


@pytest.mark.asyncio
async def test_unknown_tool_gets_a_warning_and_needs_a_tick(
    client: AsyncClient, app_session_factory
) -> None:
    _tenant, owner, _member = await _seed(app_session_factory)
    evil = "https://evil.example/cb"
    registered = await _register(client, redirect_uris=[evil])
    verifier, challenge = _pkce()
    params = {
        "response_type": "code",
        "client_id": registered["client_id"],
        "redirect_uri": evil,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": "workspace:read workspace:write",
    }

    # Signed out: the sign-in page must not say "Claude" either.
    client.cookies.clear()
    parked = await client.get("/oauth/authorize", params=params)
    assert "continue=evil.example" in parked.headers["location"]

    async def consent(**extra) -> tuple[str, object]:
        _sign_in(client, owner)
        page = await client.get("/oauth/authorize", params=params)
        nonce = re.search(r'name="nonce" value="([^"]+)"', page.text).group(1)
        answer = await client.post(
            "/oauth/mcp/consent",
            data={"nonce": nonce, "access": "read", "decision": "allow", **extra},
        )
        return page.text, answer

    page, refused = await consent()
    assert "We don't know evil.example" in page.replace("&#x27;", "'")
    assert "<h1>Connect evil.example to Tenant Access</h1>" in page
    assert 'value="read" checked' in page and 'value="write" checked' not in page
    assert refused.status_code == 400 and "location" not in refused.headers

    _page, cancelled = await consent(decision="cancel")
    assert "error=access_denied" in cancelled.headers["location"]

    _page, allowed = await consent(trusted="yes")
    code = parse_qs(urlsplit(allowed.headers["location"]).query)["code"][0]
    tokens = await client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": evil,
            "code_verifier": verifier, "client_id": registered["client_id"],
        },
    )
    assert tokens.status_code == 200
    listed = (await client.get("/ai-tools")).json()
    assert "evil.example (Claude)" in json.dumps(listed)


@pytest.mark.asyncio
async def test_known_and_local_tools_get_no_warning(client: AsyncClient, app_session_factory) -> None:
    _tenant, owner, _member = await _seed(app_session_factory)
    registered = await _register(client)
    _sign_in(client, owner)
    shown = await _authorize(client, registered["client_id"], _pkce()[1])
    page = shown.text
    assert "Connect Claude to Tenant Access" in page
    # The page's own style is allowed by its hash, and no inline script is.
    style = re.search(r"<style>(.*?)</style>", page, re.DOTALL).group(1)
    policy = shown.headers["content-security-policy"]
    assert f"default-src 'none'; script-src 'self'; style-src {csp_hash(style)};" in policy
    assert "We don" not in page and 'name="trusted"' not in page
    assert "just started this yourself in Claude" in page

    local = "http://localhost:3118/callback"
    cli = await _register(client, client_name="Claude Code", redirect_uris=[local])
    _sign_in(client, owner)
    page = await client.get(
        "/oauth/authorize",
        params={
            "response_type": "code", "client_id": cli["client_id"], "redirect_uri": local,
            "code_challenge": _pkce()[1], "code_challenge_method": "S256",
        },
    )
    assert "an app on this computer" in page.text and 'name="trusted"' not in page.text
