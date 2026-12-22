"""Access tokens for AI tools (Claude, Codex, ...) that use the workspace through MCP.

Each token belongs to one admin and acts with that admin's rights. Only a SHA-256
hash of the token is stored. Tenant data under FORCE RLS.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import Boolean, DateTime, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class AiToolToken(Base):
    __tablename__ = "ai_tool_tokens"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    # The admin the tool acts as. Deleting the person deletes their tokens.
    user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    key_hint: Mapped[str] = mapped_column(String(8), nullable=False)
    # False: read only. True: may also use the write tools.
    can_write: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # None: every tool its access allows. Otherwise only these MCP tool names.
    allowed_tools: Mapped[list[str] | None] = mapped_column(ARRAY(String(40)), nullable=True)
    # Set for a connection made through OAuth (claude.ai, ChatGPT, Codex): the
    # registered client, a rotating refresh token, and when the current access
    # token runs out. A pasted token has none of these.
    client_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("mcp_clients.client_id", ondelete="CASCADE"), nullable=True
    )
    refresh_hash: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    access_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    user: Mapped["User"] = relationship()


class McpClient(Base):
    """A client registered through dynamic client registration. Shared by all companies."""

    __tablename__ = "mcp_clients"

    client_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_name: Mapped[str] = mapped_column(String(120), nullable=False)
    redirect_uris: Mapped[list[str]] = mapped_column(ARRAY(String(2048)), nullable=False)
    # None for public clients (PKCE only).
    secret_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class McpAuthCode(Base):
    """A single-use authorization code. Tenant data under FORCE RLS."""

    __tablename__ = "mcp_auth_codes"

    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=False
    )
    user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    client_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("mcp_clients.client_id", ondelete="CASCADE"), nullable=False
    )
    redirect_uri: Mapped[str] = mapped_column(String(2048), nullable=False)
    code_challenge: Mapped[str] = mapped_column(String(128), nullable=False)
    can_write: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AiToolRequest(Base):
    """A risky action an AI tool asked for. Nothing happens until an admin approves it
    in the dashboard. Tenant data under FORCE RLS."""

    __tablename__ = "ai_tool_requests"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=False
    )
    # The token that asked. Kept by name too, since tokens can be deleted with their owner.
    token_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("ai_tool_tokens.id", ondelete="SET NULL"), nullable=True
    )
    token_name: Mapped[str] = mapped_column(String(80), nullable=False)
    # The admin the token acts as.
    requested_by_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # The MCP tool's name: deactivate_user, reactivate_user, grant_app_access or
    # remove_app_access.
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    target_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # The app the request is about. None for requests about the person only.
    client_pk: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("oauth_clients.id", ondelete="CASCADE"), nullable=True
    )
    # pending, approved, rejected. A pending request past expires_at counts as expired.
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_by_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    target: Mapped["User"] = relationship(foreign_keys=[target_user_id])
    app: Mapped["OAuthClient | None"] = relationship(foreign_keys=[client_pk])
    requested_by: Mapped["User | None"] = relationship(foreign_keys=[requested_by_id])
    decided_by: Mapped["User | None"] = relationship(foreign_keys=[decided_by_id])
