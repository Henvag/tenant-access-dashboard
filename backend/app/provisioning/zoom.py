"""Zoom accounts through Zoom's own user API (https://developers.zoom.us/docs/api/users/).

Not Zoom's SCIM API, which needs a Business plan with single sign-on. The user API
works from the Pro plan. The company makes a Server-to-Server OAuth app in the Zoom
App Marketplace and gives us its account ID, client ID and client secret; we trade
them for an access token (valid for an hour) every time we connect.

How Zoom differs from Slack:
- A new account starts as an invitation. Zoom emails the person, and the account is
  ``pending`` until they accept. Zoom drops invitations that aren't accepted in time.
- A pending user can't be deactivated. The invitation is withdrawn instead, with
  ``DELETE ?action=disassociate``. We never send ``action=delete``, which would erase
  a person's meetings and recordings.
- New accounts are Basic (free). Licences cost money, so an admin gives them out in
  Zoom. Zoom also takes the licence away when an account is deactivated.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from urllib.parse import quote

import httpx

from app.provisioning.base import TIMEOUT, Person, ProvisionError, RemoteUser, send

TOKEN_URL = "https://zoom.us/oauth/token"
API_URL = "https://api.zoom.us/v2"

# What the calls below need. Older apps have the one classic scope that covers them all.
CLASSIC_SCOPE = "user:write:admin"
GRANULAR_SCOPES = frozenset(
    {
        "user:read:user:admin",
        "user:write:user:admin",
        "user:update:status:admin",
        "user:delete:user:admin",
    }
)

_BASIC = 1

# Zoom's own error codes (in the body, next to the HTTP status).
_NOT_FOUND = {1001, 1120}  # no such user; the invitation ran out
_ERRORS = {
    1005: "zoom_email_taken",
    2033: "zoom_user_limit",
    3412: "zoom_user_limit",
    4711: "zoom_scope_missing",
}

# Tests swap this for an httpx.MockTransport.
_transport: httpx.AsyncBaseTransport | None = None


def pack_secret(account_id: str, client_id: str, client_secret: str) -> str:
    """The three values as one string, to encrypt and store."""
    return json.dumps(
        {"account_id": account_id, "client_id": client_id, "client_secret": client_secret}
    )


def _body(response: httpx.Response) -> dict:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _retry_after(response: httpx.Response) -> float:
    """Seconds, or for the daily limit a date and time."""
    value = response.headers.get("retry-after", "")
    try:
        wait = float(value)
    except ValueError:
        try:
            until = datetime.fromisoformat(value)
        except ValueError:
            return 30.0
        if until.tzinfo is None:
            until = until.replace(tzinfo=UTC)
        wait = (until - datetime.now(UTC)).total_seconds()
    return max(1.0, min(wait, 24 * 3600.0))


def _raise_if_busy(response: httpx.Response) -> None:
    if response.status_code == 429:
        raise ProvisionError("provision_rate_limited", retry_after=_retry_after(response))
    if response.status_code >= 500:
        raise ProvisionError("provision_app_down", retry_after=60.0)


def _is_missing(response: httpx.Response) -> bool:
    return response.status_code in (400, 404) and _body(response).get("code") in _NOT_FOUND


def _raise_for(response: httpx.Response) -> None:
    if response.status_code < 300:
        return
    _raise_if_busy(response)
    body = _body(response)
    code = body.get("code")
    message = str(body.get("message") or "").lower()
    if code in _ERRORS:
        raise ProvisionError(_ERRORS[code])
    if code == 200 and "admin users" in message:
        raise ProvisionError("zoom_admin_account")
    if code == 300 and "zoom events" in message:
        raise ProvisionError("zoom_upcoming_event")
    if response.status_code == 401:
        raise ProvisionError("zoom_key_rejected")
    if response.status_code == 403 or "permission" in message:
        raise ProvisionError("zoom_scope_missing")
    if isinstance(code, int):
        raise ProvisionError(f"zoom_{code}")
    raise ProvisionError("provision_app_error")


async def _token(http: httpx.AsyncClient, secret: str) -> dict:
    keys = json.loads(secret)
    response = await send(
        http,
        "POST",
        TOKEN_URL,
        data={"grant_type": "account_credentials", "account_id": keys["account_id"]},
        auth=(keys["client_id"], keys["client_secret"]),
    )
    _raise_if_busy(response)
    body = _body(response)
    if response.status_code >= 300 or not body.get("access_token"):
        raise ProvisionError("zoom_key_rejected")
    return body


def _http() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=API_URL,
        headers={"Accept": "application/json"},
        timeout=TIMEOUT,
        follow_redirects=False,
        transport=_transport,
    )


@asynccontextmanager
async def connect(secret: str) -> AsyncIterator[httpx.AsyncClient]:
    async with _http() as http:
        token = await _token(http, secret)
        http.headers["Authorization"] = f"Bearer {token['access_token']}"
        yield http


async def verify(secret: str) -> None:
    """Raise ProvisionError unless the keys work and the app has the scopes we need.

    Zoom lists the scopes with the token. Checking them now beats finding out that
    ``user:update:status:admin`` is missing the day someone leaves.
    """
    async with _http() as http:
        token = await _token(http, secret)
    scopes = set(str(token.get("scope") or "").split())
    if CLASSIC_SCOPE not in scopes and not GRANULAR_SCOPES <= scopes:
        raise ProvisionError("zoom_scope_missing")


def _path(user: str) -> str:
    return f"/users/{quote(user, safe='')}"


async def get_user(http: httpx.AsyncClient, remote_id: str) -> RemoteUser | None:
    response = await send(http, "GET", _path(remote_id))
    if _is_missing(response):
        return None
    _raise_for(response)
    body = response.json()
    status = body.get("status") or "active"
    return RemoteUser(id=str(body["id"]), active=status == "active", pending=status == "pending")


async def find_by_email(http: httpx.AsyncClient, email: str) -> RemoteUser | None:
    """Zoom takes an email address wherever it takes a user ID."""
    return await get_user(http, email)


async def create_user(http: httpx.AsyncClient, person: Person) -> RemoteUser:
    display, given, family = person.names()
    response = await send(
        http,
        "POST",
        "/users",
        json={
            "action": "create",
            "user_info": {
                "email": person.email,
                "type": _BASIC,
                "first_name": given,
                "last_name": family,
                "display_name": display,
            },
        },
    )
    _raise_for(response)
    invited = RemoteUser(id=str(response.json()["id"]), active=False, pending=True)
    # The answer doesn't say whether they have to accept first, so look. If that fails
    # the account is still made: call it an invitation, which is checked again later.
    try:
        return await get_user(http, invited.id) or invited
    except ProvisionError:
        return invited


async def set_active(http: httpx.AsyncClient, remote_id: str, active: bool) -> None:
    response = await send(
        http,
        "PUT",
        f"{_path(remote_id)}/status",
        json={"action": "activate" if active else "deactivate"},
    )
    _raise_for(response)


async def withdraw_invite(http: httpx.AsyncClient, remote_id: str) -> None:
    """Only for pending users: for an active one this would cut the account loose instead."""
    response = await send(
        http, "DELETE", _path(remote_id), params={"action": "disassociate"}
    )
    if not _is_missing(response):
        _raise_for(response)
