"""Audit types for scheduled deletion of old events and for the company data export.

- audit_pruned: old audit events were deleted on schedule (app/auth/retention.py).
  Its details hold the last deleted event's number and hash, so the hash chain
  can still be checked from there.
- company_exported: the owner downloaded the company's data.

Revision ID: 036_audit_retention_export
Revises: 034_saml_cert_rls
Create Date: 2026-12-22
"""

from collections.abc import Sequence

from alembic import op

revision: str = "036_audit_retention_export"
down_revision: str | None = "034_saml_cert_rls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for value in ("audit_pruned", "company_exported"):
        op.execute(f"ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS '{value}'")


def downgrade() -> None:
    # Postgres cannot drop a value from an enum; the unused values are harmless.
    pass
