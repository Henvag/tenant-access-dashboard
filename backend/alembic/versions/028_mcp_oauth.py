"""OAuth sign-in for the MCP server (claude.ai connectors, ChatGPT and Codex plugins).

- mcp_clients: clients registered through dynamic client registration
  (RFC 7591). Not tenant data: a client such as Claude is shared by every
  company, and the company is picked when a person signs in and consents.
- mcp_auth_codes: single-use authorization codes. Tenant data under FORCE RLS;
  a code names its tenant, like a token does.
- ai_tool_tokens gets client_id, refresh_hash and access_expires_at, so a
  connection made through OAuth is an AI tool row with a short-lived access
  token and a rotating refresh token.

Revision ID: 028_mcp_oauth
Revises: 027_ai_tools
Create Date: 2026-11-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "028_mcp_oauth"
down_revision: str | None = "027_ai_tools"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_PREDICATE = "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"


def upgrade() -> None:
    op.create_table(
        "mcp_clients",
        sa.Column("client_id", sa.String(64), nullable=False),
        sa.Column("client_name", sa.String(120), nullable=False),
        sa.Column("redirect_uris", postgresql.ARRAY(sa.String(2048)), nullable=False),
        sa.Column("secret_hash", sa.String(128), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("client_id", name=op.f("pk_mcp_clients")),
    )

    op.create_table(
        "mcp_auth_codes",
        sa.Column("code_hash", sa.String(64), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", sa.String(64), nullable=False),
        sa.Column("redirect_uri", sa.String(2048), nullable=False),
        sa.Column("code_challenge", sa.String(128), nullable=False),
        sa.Column("can_write", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"],
            name=op.f("fk_mcp_auth_codes_tenant_id_tenants"), ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"],
            name=op.f("fk_mcp_auth_codes_user_id_users"), ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["client_id"], ["mcp_clients.client_id"],
            name=op.f("fk_mcp_auth_codes_client_id_mcp_clients"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("code_hash", name=op.f("pk_mcp_auth_codes")),
    )
    op.create_index(op.f("ix_mcp_auth_codes_tenant_id"), "mcp_auth_codes", ["tenant_id"])
    op.execute("ALTER TABLE mcp_auth_codes ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE mcp_auth_codes FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY mcp_auth_codes_tenant_isolation ON mcp_auth_codes
        USING ({TENANT_PREDICATE})
        WITH CHECK ({TENANT_PREDICATE})
        """
    )

    op.add_column("ai_tool_tokens", sa.Column("client_id", sa.String(64), nullable=True))
    op.add_column("ai_tool_tokens", sa.Column("refresh_hash", sa.String(64), nullable=True))
    op.add_column(
        "ai_tool_tokens", sa.Column("access_expires_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_unique_constraint(
        op.f("uq_ai_tool_tokens_refresh_hash"), "ai_tool_tokens", ["refresh_hash"]
    )
    op.create_foreign_key(
        op.f("fk_ai_tool_tokens_client_id_mcp_clients"),
        "ai_tool_tokens", "mcp_clients", ["client_id"], ["client_id"], ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_ai_tool_tokens_client_id_mcp_clients"), "ai_tool_tokens", type_="foreignkey"
    )
    op.drop_constraint(op.f("uq_ai_tool_tokens_refresh_hash"), "ai_tool_tokens", type_="unique")
    op.drop_column("ai_tool_tokens", "access_expires_at")
    op.drop_column("ai_tool_tokens", "refresh_hash")
    op.drop_column("ai_tool_tokens", "client_id")
    op.execute("DROP POLICY IF EXISTS mcp_auth_codes_tenant_isolation ON mcp_auth_codes")
    op.drop_index(op.f("ix_mcp_auth_codes_tenant_id"), table_name="mcp_auth_codes")
    op.drop_table("mcp_auth_codes")
    op.drop_table("mcp_clients")
