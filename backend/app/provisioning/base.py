"""What the account connectors (``scim.py`` for Slack, ``zoom.py``) share.

A connector is a module with these functions, all of which raise
``ProvisionError`` when the app says no or can't be reached:

- ``verify(secret)``: check a credential before it is saved.
- ``connect(secret)``: async context manager giving a signed-in HTTP client.
- ``get_user``, ``find_by_email``, ``create_user``, ``set_active``.
- ``withdraw_invite``: only for apps where a new account starts as an invitation.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx

TIMEOUT = 10.0


class ProvisionError(Exception):
    """``code`` is short and safe to show. ``retry_after`` is set when trying again may help."""

    def __init__(self, code: str, *, retry_after: float | None = None):
        super().__init__(code)
        self.code = code[:64]
        self.retry_after = retry_after


@dataclass
class RemoteUser:
    id: str
    active: bool
    # Invited, but they haven't accepted yet. Never set for apps without invitations.
    pending: bool = False


@dataclass
class Person:
    email: str
    display_name: str | None

    def names(self) -> tuple[str, str, str]:
        """Display name, first name and last name (which may be empty)."""
        display = (self.display_name or "").strip() or self.email.split("@", 1)[0]
        given, _, family = display.partition(" ")
        return display, given, family.strip()


async def send(http: httpx.AsyncClient, method: str, url: str, **kw) -> httpx.Response:
    try:
        return await http.request(method, url, **kw)
    except httpx.HTTPError as exc:
        raise ProvisionError("provision_unreachable", retry_after=60.0) from exc
