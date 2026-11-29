"""Per-token tool limits: an admin can narrow which MCP tools a token may call.

- ai_tool_tokens.allowed_tools: NULL means every tool the token's access allows.
- audit_event_type: ai_tool_changed.

Revision ID: 030_ai_tool_allowed_tools
Revises: 029_ai_tool_requests
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "030_ai_tool_allowed_tools"
down_revision: str | None = "029_ai_tool_requests"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        DO $$ BEGIN
            ALTER TYPE audit_event_type ADD VALUE 'ai_tool_changed';
        EXCEPTION
            WHEN duplicate_object THEN NULL;
        END $$;
        """
    )
    op.add_column(
        "ai_tool_tokens",
        sa.Column("allowed_tools", postgresql.ARRAY(sa.String(40)), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("ai_tool_tokens", "allowed_tools")
