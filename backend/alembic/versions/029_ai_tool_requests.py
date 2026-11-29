"""AI tool requests: risky MCP actions wait for an admin's approval.

- ai_tool_requests: one row per action an AI tool asked for (today only
  deactivate_user). Nothing happens until an admin approves it in the dashboard.
  Tenant data under FORCE RLS.
- audit_event_type: ai_action_requested, ai_action_rejected. An approved request
  writes the usual user_disabled event.

Revision ID: 029_ai_tool_requests
Revises: 028_mcp_oauth
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "029_ai_tool_requests"
down_revision: str | None = "028_mcp_oauth"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_PREDICATE = "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"
NEW_EVENTS = ("ai_action_requested", "ai_action_rejected")


def _uuid(name: str, **kw) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), **kw)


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

    op.create_table(
        "ai_tool_requests",
        _uuid("id", nullable=False),
        _uuid("tenant_id", nullable=False),
        _uuid("token_id", nullable=True),
        sa.Column("token_name", sa.String(80), nullable=False),
        _uuid("requested_by_id", nullable=True),
        sa.Column("action", sa.String(40), nullable=False),
        _uuid("target_user_id", nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        _uuid("decided_by_id", nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"],
            name=op.f("fk_ai_tool_requests_tenant_id_tenants"), ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["token_id"], ["ai_tool_tokens.id"],
            name=op.f("fk_ai_tool_requests_token_id_ai_tool_tokens"), ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by_id"], ["users.id"],
            name=op.f("fk_ai_tool_requests_requested_by_id_users"), ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["target_user_id"], ["users.id"],
            name=op.f("fk_ai_tool_requests_target_user_id_users"), ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["decided_by_id"], ["users.id"],
            name=op.f("fk_ai_tool_requests_decided_by_id_users"), ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_tool_requests")),
    )
    op.create_index(op.f("ix_ai_tool_requests_tenant_id"), "ai_tool_requests", ["tenant_id"])
    op.execute("ALTER TABLE ai_tool_requests ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE ai_tool_requests FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY ai_tool_requests_tenant_isolation ON ai_tool_requests
        USING ({TENANT_PREDICATE})
        WITH CHECK ({TENANT_PREDICATE})
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS ai_tool_requests_tenant_isolation ON ai_tool_requests")
    op.drop_index(op.f("ix_ai_tool_requests_tenant_id"), table_name="ai_tool_requests")
    op.drop_table("ai_tool_requests")
