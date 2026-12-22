"""The signed-in session. It lives in a signed cookie; the server only remembers which
sessions were signed out."""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from time import time
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import EndedSession, User
from app.oauth.pending import PENDING_KEYS

_SESSION_ID = "sid"
_SIGNED_IN_AT = "signed_in_at"


def write_login_session(session_data: dict, user: User, *, same_sign_in: bool = False) -> None:
    """Start a session. ``same_sign_in`` keeps its id and time, for someone who only moves
    to another of their companies."""
    # Keep a parked app sign-in (OpenID Connect or SAML) across re-login so SSO can resume.
    keep = PENDING_KEYS + ((_SESSION_ID, _SIGNED_IN_AT) if same_sign_in else ())
    kept = {key: session_data[key] for key in keep if session_data.get(key)}
    session_data.clear()
    session_data["user_id"] = str(user.id)
    session_data["tenant_id"] = str(user.tenant_id)
    session_data["role"] = user.role.value
    session_data[_SESSION_ID] = secrets.token_urlsafe(24)
    session_data[_SIGNED_IN_AT] = int(time())
    session_data.update(kept)


async def read_login_session(db: AsyncSession, session_data: dict) -> tuple[UUID, UUID] | None:
    """(user id, company id) of a session that is still valid.

    The cookie's own time limit starts again each time the cookie is written, for example
    when an app sign-in passes through. The time of the sign-in itself does not move.
    """
    try:
        identities = UUID(session_data["user_id"]), UUID(session_data["tenant_id"])
    except (KeyError, TypeError, ValueError):
        return None
    # Cookies from before 2026-12-22 have neither, so they get both now.
    signed_in_at = session_data.setdefault(_SIGNED_IN_AT, int(time()))
    session_id = session_data.setdefault(_SESSION_ID, secrets.token_urlsafe(24))
    if time() - signed_in_at > settings.session_max_age_seconds:
        return None
    ended = await db.scalar(
        select(EndedSession.session_hash).where(EndedSession.session_hash == _hash(session_id))
    )
    return None if ended else identities


async def end_login_session(db: AsyncSession, session_data: dict) -> None:
    """Sign out: forget the session here and refuse every copy of its cookie."""
    session_id = session_data.get(_SESSION_ID)
    session_data.clear()
    if not session_id:
        return
    now = datetime.now(UTC)
    await db.execute(delete(EndedSession).where(EndedSession.expires_at < now))
    await db.execute(
        insert(EndedSession)
        .values(
            session_hash=_hash(session_id),
            expires_at=now + timedelta(seconds=settings.session_max_age_seconds),
        )
        .on_conflict_do_nothing()
    )
    await db.commit()


def _hash(session_id: str) -> str:
    return hashlib.sha256(session_id.encode()).hexdigest()
