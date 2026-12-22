"""Access tokens that let an AI tool (Claude, Codex, ...) use a workspace through MCP.

A token looks like ``ta_<tenant id hex>_<secret>``. The tenant part is not secret;
it tells the server which tenant to scope row-level security to before looking up
the token's hash. A token works only while its owner is an active admin.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth.rls import set_tenant_rls
from app.config import settings
from app.models import AiToolToken, Tenant, User, UserRole

PREFIX = "ta_"
# Refresh tokens and authorization codes from the OAuth flow carry their tenant too.
REFRESH_PREFIX = "tar_"
CODE_PREFIX = "tac_"
# Active (not revoked) tokens a company may hold at once.
MAX_TOKENS = 10
EXPIRY_DAYS = (30, 90, 365)
# Write last_used_at at most this often, so every MCP call is not a row update.
_TOUCH_EVERY = timedelta(minutes=1)


def new_token(tenant_id: UUID, prefix: str = PREFIX) -> str:
    return f"{prefix}{tenant_id.hex}_{secrets.token_urlsafe(32)}"


def new_refresh_token(tenant_id: UUID, connection_id: UUID) -> str:
    """A refresh token that also names its connection, so that a used one still tells
    which connection it belonged to (see ``connection_of``)."""
    start = f"{connection_id.hex}{_connection_mark(connection_id)}"
    return f"{REFRESH_PREFIX}{tenant_id.hex}_{start}{secrets.token_urlsafe(32)}"


def connection_of(refresh_token: str) -> UUID | None:
    """The connection a refresh token was made for, if we made it."""
    start = refresh_token[len(REFRESH_PREFIX) :].partition("_")[2][:64]
    try:
        connection_id = UUID(hex=start[:32])
    except ValueError:
        return None
    mark = _connection_mark(connection_id)
    return connection_id if hmac.compare_digest(start[32:].encode(), mark.encode()) else None


def _connection_mark(connection_id: UUID) -> str:
    # Without it, anyone who knows a connection's id could get it revoked.
    message = f"mcp-refresh:{connection_id.hex}".encode()
    return hmac.new(settings.session_secret.encode(), message, hashlib.sha256).hexdigest()[:32]


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def token_hint(raw: str) -> str:
    return raw[-4:]


def tenant_of(raw: str, prefix: str = PREFIX) -> UUID | None:
    if not raw.startswith(prefix):
        return None
    tenant_hex, sep, secret = raw[len(prefix) :].partition("_")
    if not sep or len(tenant_hex) != 32 or len(secret) < 20:
        return None
    try:
        return UUID(hex=tenant_hex)
    except ValueError:
        return None


@dataclass
class ToolCaller:
    token: AiToolToken
    user: User

    @property
    def tenant(self) -> Tenant:
        return self.user.tenant


def token_state(row: AiToolToken, now: datetime | None = None) -> str:
    moment = now or datetime.now(UTC)
    if row.revoked_at is not None:
        return "revoked"
    if row.expires_at <= moment:
        return "expired"
    return "active"


async def authenticate(db: AsyncSession, raw: str) -> ToolCaller | None:
    """The token's row and owner, or None if the token is unknown or no longer valid.

    Scopes the session's transaction to the token's tenant as a side effect.
    """
    tenant_id = tenant_of(raw.strip())
    if tenant_id is None:
        return None
    await set_tenant_rls(db, tenant_id)
    row = await db.scalar(
        select(AiToolToken)
        .where(AiToolToken.token_hash == hash_token(raw.strip()), AiToolToken.tenant_id == tenant_id)
        .options(selectinload(AiToolToken.user).selectinload(User.tenant))
    )
    if row is None:
        return None
    now = datetime.now(UTC)
    if token_state(row, now) != "active":
        return None
    if row.access_expires_at is not None and row.access_expires_at <= now:
        return None
    user = row.user
    if user is None or user.tenant_id != tenant_id:
        return None
    if user.disabled_at is not None or user.role != UserRole.admin:
        return None
    if row.last_used_at is None or now - row.last_used_at >= _TOUCH_EVERY:
        row.last_used_at = now
    return ToolCaller(token=row, user=user)


async def revoke_tokens_of(db: AsyncSession, user: User) -> int:
    """Revoke every active token the person owns. RLS must be set. Returns how many."""
    result = await db.execute(
        update(AiToolToken)
        .where(
            AiToolToken.tenant_id == user.tenant_id,
            AiToolToken.user_id == user.id,
            AiToolToken.revoked_at.is_(None),
        )
        .values(revoked_at=datetime.now(UTC))
    )
    return int(result.rowcount or 0)
