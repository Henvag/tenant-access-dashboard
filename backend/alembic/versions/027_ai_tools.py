"""Replace Agents with access tokens for AI tools (MCP).

- Drops team_agents: the Agents tab (company ChatGPT/Claude keys) is gone; Ask
  covers workspace questions and can use the company's own key.
- ai_tool_tokens: one row per token an admin made for Claude, Codex or another
  MCP client. Only a SHA-256 hash is stored. Tenant data under FORCE RLS.
- audit_event_type: ai_tool_created, ai_tool_revoked, ai_tool_used.

Revision ID: 027_ai_tools
Revises: 026_ask_builtin
Create Date: 2026-11-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "027_ai_tools"
down_revision: str | None = "026_ask_builtin"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_PREDICATE = "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"
NEW_EVENTS = ("ai_tool_created", "ai_tool_revoked", "ai_tool_used")


def _uuid(name: str, **kw) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), **kw)


def _tenant_rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY {table}_tenant_isolation ON {table}
        USING ({TENANT_PREDICATE})
        WITH CHECK ({TENANT_PREDICATE})
        """
    )


def upgrade() -> None:
    for value in NEW_EVENTS:
        op.execute(
            f"""
            DO $$ BEGIN
                ALTER TYPE audit_event_type ADD VALUE '{value}';
            EXCEPTION
                WHEN duplicate_object THEN NULL;
            END $$;
            """
        )

    op.execute("DROP TABLE IF EXISTS team_agents")

    op.create_table(
        "ai_tool_tokens",
        _uuid("id", nullable=False),
        _uuid("tenant_id", nullable=False),
        _uuid("user_id", nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("key_hint", sa.String(8), nullable=False),
        sa.Column("can_write", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"],
            name=op.f("fk_ai_tool_tokens_tenant_id_tenants"), ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"],
            name=op.f("fk_ai_tool_tokens_user_id_users"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_tool_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_ai_tool_tokens_token_hash")),
    )
    op.create_index(op.f("ix_ai_tool_tokens_tenant_id"), "ai_tool_tokens", ["tenant_id"])
    op.create_index(op.f("ix_ai_tool_tokens_user_id"), "ai_tool_tokens", ["user_id"])
    _tenant_rls("ai_tool_tokens")


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS ai_tool_tokens_tenant_isolation ON ai_tool_tokens")
    op.drop_index(op.f("ix_ai_tool_tokens_user_id"), table_name="ai_tool_tokens")
    op.drop_index(op.f("ix_ai_tool_tokens_tenant_id"), table_name="ai_tool_tokens")
    op.drop_table("ai_tool_tokens")

    # The old Agents table comes back empty; its keys are not recoverable.
    op.create_table(
        "team_agents",
        _uuid("id", nullable=False),
        _uuid("tenant_id", nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("model", sa.String(80), nullable=False),
        sa.Column("secret", sa.Text(), nullable=False),
        sa.Column("key_hint", sa.String(8), nullable=False),
        sa.Column(
            "access_policy",
            postgresql.ENUM(name="oauth_access_policy", create_type=False),
            nullable=False,
            server_default="everyone",
        ),
        sa.Column("workspace_context", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("position", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_team_agents_tenant_id", "team_agents", ["tenant_id"])
    _tenant_rls("team_agents")
