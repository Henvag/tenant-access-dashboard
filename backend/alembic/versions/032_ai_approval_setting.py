"""Company setting: whether an AI tool's deactivate_user waits for approval.

- tenants.ai_approval_required, default true (the safe mode from 029).
- audit_event_type: ai_approval_changed.

Revision ID: 032_ai_approval_setting
Revises: 031_audit_chain
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "032_ai_approval_setting"
down_revision: str | None = "031_audit_chain"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        DO $$ BEGIN
            ALTER TYPE audit_event_type ADD VALUE 'ai_approval_changed';
        EXCEPTION
            WHEN duplicate_object THEN NULL;
        END $$;
        """
    )
    op.add_column(
        "tenants",
        sa.Column("ai_approval_required", sa.Boolean(), nullable=False, server_default="true"),
    )


def downgrade() -> None:
    op.drop_column("tenants", "ai_approval_required")
