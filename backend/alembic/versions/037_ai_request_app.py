"""AI tool requests can be about one app: giving or removing a person's access to it.

- ai_tool_requests.client_pk: the app, NULL for requests about the person only.
  Deleting the app deletes the requests about it.

Revision ID: 037_ai_request_app
Revises: 036_audit_retention_export
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "037_ai_request_app"
down_revision: str | None = "036_audit_retention_export"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "ai_tool_requests",
        sa.Column("client_pk", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_ai_tool_requests_client_pk_oauth_clients"),
        "ai_tool_requests",
        "oauth_clients",
        ["client_pk"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    # The older code runs every request as "deactivate this person", so waiting requests
    # for anything else must not survive a downgrade.
    op.execute(
        "DELETE FROM ai_tool_requests WHERE status = 'pending' AND action <> 'deactivate_user'"
    )
    op.drop_constraint(
        op.f("fk_ai_tool_requests_client_pk_oauth_clients"), "ai_tool_requests", type_="foreignkey"
    )
    op.drop_column("ai_tool_requests", "client_pk")
