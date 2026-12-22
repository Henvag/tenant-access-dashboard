from datetime import datetime

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class EndedSession(Base):
    """A session someone signed out of. The cookie holds the whole session, so without
    this a copy of it would keep working. Only a hash of a random id: no person and no
    company, so nothing to scope with RLS. Rows go once the session would have ended."""

    __tablename__ = "ended_sessions"

    session_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
