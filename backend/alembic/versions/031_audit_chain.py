"""Tamper-evident audit log: a hash chain per company.

- audit_events.chain_seq, audit_events.chain_hash (see app/auth/audit_chain.py),
  unique per company.
- Existing events are chained in time order. The demo company stays unchained.

Revision ID: 031_audit_chain
Revises: 030_ai_tool_allowed_tools
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from app.auth.audit_chain import GENESIS, content, link

revision: str = "031_audit_chain"
down_revision: str | None = "030_ai_tool_allowed_tools"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DEMO_TENANT_ID = "6d656d6f-0000-4000-8000-000000000001"


def upgrade() -> None:
    op.add_column("audit_events", sa.Column("chain_seq", sa.BigInteger(), nullable=True))
    op.add_column("audit_events", sa.Column("chain_hash", sa.String(64), nullable=True))
    op.create_index(
        "uq_audit_events_tenant_chain_seq",
        "audit_events",
        ["tenant_id", "chain_seq"],
        unique=True,
        postgresql_where=sa.text("chain_seq IS NOT NULL"),
    )

    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "SELECT id, tenant_id, created_at, event_type::text, idp::text, error_code, details "
            "FROM audit_events WHERE tenant_id <> CAST(:demo AS uuid) "
            "ORDER BY tenant_id, created_at, id"
        ).columns(
            sa.column("id"), sa.column("tenant_id"), sa.column("created_at"),
            sa.column("event_type"), sa.column("idp"), sa.column("error_code"),
            sa.column("details", JSONB),
        ),
        {"demo": DEMO_TENANT_ID},
    ).fetchall()
    current = None
    previous = GENESIS
    seq = 0
    updates = []
    for row in rows:
        if row.tenant_id != current:
            current, previous, seq = row.tenant_id, GENESIS, 0
        seq += 1
        previous = link(
            previous,
            content(
                tenant_id=row.tenant_id,
                seq=seq,
                created_at=row.created_at,
                event_type=row.event_type,
                idp=row.idp,
                error_code=row.error_code,
                details=row.details,
            ),
        )
        updates.append({"id": row.id, "seq": seq, "hash": previous})
    if updates:
        bind.execute(
            sa.text("UPDATE audit_events SET chain_seq = :seq, chain_hash = :hash WHERE id = :id"),
            updates,
        )


def downgrade() -> None:
    op.drop_index("uq_audit_events_tenant_chain_seq", table_name="audit_events")
    op.drop_column("audit_events", "chain_hash")
    op.drop_column("audit_events", "chain_seq")
