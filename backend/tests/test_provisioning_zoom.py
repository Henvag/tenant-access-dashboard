"""Zoom accounts follow access in Tenant Access, against a simulated Zoom API.

The answers copy Zoom's documented ones (https://developers.zoom.us/docs/api/users/):
status codes, error codes in the body, and pending users until an invitation is accepted.
"""

import base64
import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.agents.secrets import decrypt_secret
from app.auth.rls import set_tenant_rls
from app.models import AppAccount, OAuthClient, ProvisionOutbox
from app.provisioning import zoom
from app.provisioning.base import ProvisionError
from tests.test_provisioning import (  # noqa: F401  (client is a fixture)
    _cookie,
    _drain,
    _events,
    _grant,
    _seed,
    client,
)

pytestmark = pytest.mark.asyncio

KEYS = {"account_id": "acc-1", "client_id": "cid-1", "client_secret": "sec-1234"}
SCOPES = " ".join(sorted(zoom.GRANULAR_SCOPES))


class FakeZoom:
    """Enough of https://api.zoom.us/v2 and the token endpoint to provision users."""

    def __init__(self) -> None:
        self.users: dict[str, dict] = {}
        self.scope = SCOPES
        self.busy = 0  # answer this many writes with 429
        self.retry_after = "5"
        self.calls: list[str] = []
        self.next_id = 1

    def add(self, email: str, status: str = "active", **extra) -> str:
        uid = f"Zm{self.next_id:04d}=="  # Zoom ids can hold characters a path must escape
        self.next_id += 1
        self.users[uid] = {"id": uid, "email": email, "type": 1, "status": status, **extra}
        return uid

    def by_email(self, email: str) -> dict | None:
        return next((u for u in self.users.values() if u["email"] == email), None)

    def accept(self, email: str, *, new_id: bool = False) -> None:
        user = self.by_email(email)
        user["status"] = "active"
        if new_id:
            del self.users[user["id"]]
            user["id"] = "Existing0001"
            self.users[user["id"]] = user

    def writes(self) -> list[str]:
        return [c for c in self.calls if not c.startswith(("GET", "POST /oauth"))]

    @staticmethod
    def _error(status: int, code: int, message: str) -> httpx.Response:
        return httpx.Response(status, json={"code": code, "message": message})

    def _token(self, request: httpx.Request) -> httpx.Response:
        form = parse_qs(request.content.decode())
        assert form["grant_type"] == ["account_credentials"]
        basic = base64.b64encode(f"{KEYS['client_id']}:{KEYS['client_secret']}".encode()).decode()
        if request.headers["authorization"] != f"Basic {basic}":
            return httpx.Response(
                401, json={"reason": "Invalid client_id or client_secret", "error": "invalid_client"}
            )
        if form["account_id"] != [KEYS["account_id"]]:
            return httpx.Response(400, json={"reason": "Bad Request", "error": "invalid_request"})
        return httpx.Response(
            200,
            json={
                "access_token": "tok",
                "token_type": "bearer",
                "expires_in": 3599,
                "scope": self.scope,
                "api_url": "https://api.zoom.us",
            },
        )

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(f"{request.method} {request.url.path}")
        if request.url.host == "zoom.us":
            assert request.url.path == "/oauth/token"
            return self._token(request)
        assert request.url.host == "api.zoom.us"
        if request.headers.get("authorization") != "Bearer tok":
            return self._error(401, 124, "Invalid access token.")
        if request.method != "GET" and self.busy:
            self.busy -= 1
            return httpx.Response(
                429, headers={"Retry-After": self.retry_after}, json={"code": 429, "message": "busy"}
            )
        path = request.url.path.removeprefix("/v2")
        if path == "/users" and request.method == "POST":
            body = json.loads(request.content)
            assert body["action"] == "create"
            info = body["user_info"]
            assert info["type"] == 1  # never hand out paid licences
            if self.by_email(info["email"]):
                return self._error(409, 1005, f'Email "{info["email"]}" has already been used.')
            uid = self.add(status="pending", **info)
            made = self.users[uid]
            return httpx.Response(
                201, json={k: made[k] for k in ("id", "email", "first_name", "last_name", "type")}
            )
        ref, _, rest = path.removeprefix("/users/").partition("/")
        user = self.users.get(ref) or self.by_email(ref)
        if user is None:
            return self._error(404, 1001, f"User does not exist: {ref}.")
        if request.method == "GET":
            return httpx.Response(200, json=user)
        if request.method == "PUT" and rest == "status":
            action = json.loads(request.content)["action"]
            if user["status"] == "pending":
                return self._error(404, 1001, f"User does not exist: {ref}.")
            if user.get("admin"):
                return self._error(
                    400,
                    200,
                    "Zoom Room and Admin users' status cannot be activated or deactivated.",
                )
            user["status"] = {"activate": "active", "deactivate": "inactive"}[action]
            return httpx.Response(204)
        if request.method == "DELETE":
            assert request.url.params["action"] == "disassociate"
            assert user["status"] == "pending", "only invitations may be removed"
            del self.users[user["id"]]
            return httpx.Response(204)
        raise AssertionError(f"unexpected call {request.method} {path}")


@pytest.fixture
def fake(monkeypatch) -> FakeZoom:
    server = FakeZoom()
    monkeypatch.setattr(zoom, "_transport", httpx.MockTransport(server.handler))
    return server


async def _connect(client: AsyncClient, owner, app, **keys) -> httpx.Response:  # noqa: F811
    return await client.put(
        f"/apps/{app.id}/provisioning",
        json={"kind": "zoom", **KEYS, **keys},
        cookies=_cookie(owner),
    )


async def _account(client: AsyncClient, owner, app) -> dict:  # noqa: F811
    response = await client.get(f"/apps/{app.id}/accounts", cookies=_cookie(owner))
    (row,) = response.json()["accounts"]
    return row


async def _make_due(factory, tenant, app) -> datetime:
    """Pull the queued check forward to now. Returns when it would have run."""
    async with factory() as session:
        await set_tenant_rls(session, tenant.id)
        account = await session.scalar(select(AppAccount).where(AppAccount.client_pk == app.id))
        outbox = await session.get(ProvisionOutbox, account.id)
        due = outbox.next_attempt_at
        outbox.next_attempt_at = datetime.now(UTC)
        await session.commit()
        return due


async def _actions(factory, tenant) -> list[str]:
    return [e.details["action"] for e in await _events(factory, tenant)]


async def _invited(factory, client, fake):  # noqa: F811
    """Anna has access and an invitation she hasn't answered."""
    tenant, owner, anna, app = await _seed(factory)
    assert (await _connect(client, owner, app)).status_code == 200
    await _grant(client, owner, app, [anna.id])
    await _drain(factory)
    assert fake.by_email(anna.email)["status"] == "pending"
    return tenant, owner, anna, app


async def test_keys_are_checked_before_saving(app_session_factory, client, fake):  # noqa: F811
    tenant, owner, _anna, app = await _seed(app_session_factory)
    for wrong in ({"client_secret": "nope"}, {"account_id": "someone-else"}):
        bad = await _connect(client, owner, app, **wrong)
        assert (bad.status_code, bad.json()["detail"]) == (400, "zoom_key_rejected")
    assert (await _connect(client, owner, app, account_id=" ")).status_code == 422

    saved = await _connect(client, owner, app)
    assert saved.status_code == 200, saved.text
    assert saved.json()["provision_kind"] == "zoom"
    assert saved.json()["provision_key_hint"] == "1234"
    assert KEYS["client_secret"] not in saved.text
    async with app_session_factory() as session:
        await set_tenant_rls(session, tenant.id)
        row = await session.get(OAuthClient, app.id)
        assert KEYS["client_secret"] not in row.provision_secret
        assert json.loads(decrypt_secret(row.provision_secret)) == KEYS


async def test_a_missing_scope_is_caught_when_saving(app_session_factory, client, fake):  # noqa: F811
    _tenant, owner, _anna, app = await _seed(app_session_factory)
    fake.scope = "user:read:user:admin user:write:user:admin"  # could invite, never deactivate
    bad = await _connect(client, owner, app)
    assert (bad.status_code, bad.json()["detail"]) == (400, "zoom_scope_missing")
    fake.scope = "user:write:admin"  # an older app's classic scope covers everything
    assert (await _connect(client, owner, app)).status_code == 200


async def test_invite_accept_disable_enable(app_session_factory, client, fake):  # noqa: F811
    tenant, owner, anna, app = await _invited(app_session_factory, client, fake)
    made = fake.by_email(anna.email)
    assert (made["first_name"], made["last_name"]) == ("Anna", "Berg")
    row = await _account(client, owner, app)
    assert (row["status"], row["queued"], row["last_error"]) == ("invited", False, None)

    fake.accept(anna.email)
    due = await _make_due(app_session_factory, tenant, app)
    assert timedelta(hours=23) < due - datetime.now(UTC) <= timedelta(days=1)
    await _drain(app_session_factory)
    assert (await _account(client, owner, app))["status"] == "active"

    for disabled, status in ((True, "inactive"), (False, "active")):
        await client.patch(
            f"/users/{anna.id}", json={"disabled": disabled}, cookies=_cookie(owner)
        )
        await _drain(app_session_factory)
        assert fake.by_email(anna.email)["status"] == status
    assert await _actions(app_session_factory, tenant) == [
        "invited", "joined", "deactivated", "reactivated",
    ]


async def test_still_unanswered_is_quiet(app_session_factory, client, fake):  # noqa: F811
    tenant, _owner, _anna, app = await _invited(app_session_factory, client, fake)
    writes = len(fake.writes())
    await _make_due(app_session_factory, tenant, app)
    await _drain(app_session_factory)
    assert len(fake.writes()) == writes
    assert await _actions(app_session_factory, tenant) == ["invited"]
    assert await _make_due(app_session_factory, tenant, app) > datetime.now(UTC)


async def test_losing_access_withdraws_the_invitation(app_session_factory, client, fake):  # noqa: F811
    tenant, owner, anna, app = await _invited(app_session_factory, client, fake)
    await _grant(client, owner, app, [])
    await _drain(app_session_factory)
    assert fake.users == {}
    assert (await _account(client, owner, app))["status"] == "none"

    # Access again means a new invitation.
    await _grant(client, owner, app, [anna.id])
    await _drain(app_session_factory)
    assert fake.by_email(anna.email)["status"] == "pending"
    assert await _actions(app_session_factory, tenant) == [
        "invited", "invite_withdrawn", "invited",
    ]


async def test_accepting_with_another_id_still_gets_deactivated(
    app_session_factory, client, fake  # noqa: F811
):
    """Someone who already had a Zoom login may not keep the id the invitation had."""
    tenant, owner, anna, app = await _invited(app_session_factory, client, fake)
    fake.accept(anna.email, new_id=True)
    await client.patch(f"/users/{anna.id}", json={"disabled": True}, cookies=_cookie(owner))
    await _drain(app_session_factory)
    assert fake.by_email(anna.email)["status"] == "inactive"
    assert await _actions(app_session_factory, tenant) == ["invited", "deactivated"]


async def test_deleted_person_we_cannot_find_again_is_flagged(
    app_session_factory, client, fake  # noqa: F811
):
    """Their address is gone, so say it needs a look instead of claiming they are out."""
    tenant, owner, anna, app = await _invited(app_session_factory, client, fake)
    fake.accept(anna.email, new_id=True)
    await client.delete(f"/users/{anna.id}", cookies=_cookie(owner))
    await _drain(app_session_factory)
    row = await _account(client, owner, app)
    assert (row["email"], row["status"]) == ("", "failed")
    assert row["last_error"] == "provision_check_by_hand"
    assert await _actions(app_session_factory, tenant) == ["invited", "failed"]


async def test_deleting_an_invited_person_withdraws_it(app_session_factory, client, fake):  # noqa: F811
    tenant, owner, anna, app = await _invited(app_session_factory, client, fake)
    await client.delete(f"/users/{anna.id}", cookies=_cookie(owner))
    await _drain(app_session_factory)
    assert fake.users == {}
    accounts = await client.get(f"/apps/{app.id}/accounts", cookies=_cookie(owner))
    assert accounts.json()["accounts"] == []


async def test_expired_invitation_is_not_resent_until_asked(
    app_session_factory, client, fake  # noqa: F811
):
    tenant, owner, anna, app = await _invited(app_session_factory, client, fake)
    fake.users.clear()
    await _make_due(app_session_factory, tenant, app)
    await _drain(app_session_factory)
    row = await _account(client, owner, app)
    assert (row["status"], row["last_error"]) == ("failed", "provision_invite_gone")
    assert fake.users == {}

    await client.post(f"/apps/{app.id}/provisioning/sync", cookies=_cookie(owner))
    await _drain(app_session_factory)
    assert fake.by_email(anna.email)["status"] == "pending"
    assert (await _account(client, owner, app))["last_error"] is None


async def test_existing_accounts_are_linked_or_reactivated(app_session_factory, client, fake):  # noqa: F811
    tenant, owner, anna, app = await _seed(app_session_factory)
    fake.add(owner.email)
    fake.add(anna.email, "inactive")
    await _connect(client, owner, app)
    await _grant(client, owner, app, [owner.id, anna.id])
    await _drain(app_session_factory)
    assert {u["status"] for u in fake.users.values()} == {"active"}
    assert len(fake.users) == 2
    assert sorted(await _actions(app_session_factory, tenant)) == ["linked", "reactivated"]


async def test_zoom_admins_are_reported_not_skipped(app_session_factory, client, fake):  # noqa: F811
    _tenant, owner, anna, app = await _seed(app_session_factory)
    fake.add(anna.email, admin=True)
    await _connect(client, owner, app)
    await _grant(client, owner, app, [anna.id])
    await _drain(app_session_factory)
    await _grant(client, owner, app, [])
    await _drain(app_session_factory)
    row = await _account(client, owner, app)
    assert (row["status"], row["last_error"]) == ("failed", "zoom_admin_account")


async def test_busy_zoom_is_retried_when_it_says(app_session_factory, client, fake):  # noqa: F811
    tenant, owner, anna, app = await _seed(app_session_factory)
    await _connect(client, owner, app)
    fake.busy = 1
    # The daily limit answers with a time instead of seconds.
    until = datetime.now(UTC) + timedelta(hours=3)
    fake.retry_after = until.strftime("%Y-%m-%dT%H:%M:%SZ")
    await _grant(client, owner, app, [anna.id])
    await _drain(app_session_factory)
    row = await _account(client, owner, app)
    assert (row["last_error"], row["queued"]) == ("provision_rate_limited", True)
    due = await _make_due(app_session_factory, tenant, app)
    assert abs(due - until) < timedelta(seconds=30)
    await _drain(app_session_factory)
    assert fake.by_email(anna.email)["status"] == "pending"


async def test_removing_the_keys_leaves_zoom_alone(app_session_factory, client, fake):  # noqa: F811
    _tenant, owner, anna, app = await _invited(app_session_factory, client, fake)
    writes = len(fake.writes())
    gone = await client.delete(f"/apps/{app.id}/provisioning", cookies=_cookie(owner))
    assert gone.json()["provision_kind"] is None
    await client.patch(f"/users/{anna.id}", json={"disabled": True}, cookies=_cookie(owner))
    await _drain(app_session_factory)
    assert len(fake.writes()) == writes


@pytest.mark.parametrize(
    ("status", "body", "code"),
    [
        (400, {"code": 4711, "message": "Invalid access token, does not contain scopes"}, "zoom_scope_missing"),
        (400, {"code": 200, "message": "No permission."}, "zoom_scope_missing"),
        (401, {"code": 124, "message": "Invalid access token."}, "zoom_key_rejected"),
        (409, {"code": 1005, "message": "used"}, "zoom_email_taken"),
        (400, {"code": 3412, "message": "maximum"}, "zoom_user_limit"),
        (400, {"code": 300, "message": "upcoming Zoom Events scheduled"}, "zoom_upcoming_event"),
        (400, {"code": 2037, "message": "Force forbidden"}, "zoom_2037"),
        (400, None, "provision_app_error"),
        (503, None, "provision_app_down"),
    ],
)
async def test_error_codes(status, body, code):
    response = httpx.Response(status, json=body) if body else httpx.Response(status, text="<html>")
    with pytest.raises(ProvisionError) as caught:
        zoom._raise_for(response)
    assert caught.value.code == code
