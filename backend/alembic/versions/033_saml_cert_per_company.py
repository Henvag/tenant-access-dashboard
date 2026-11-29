"""One SAML signing certificate per company instead of one for everyone.

With a single shared certificate, an app that checks only the signature (and not
the issuer) would accept a response another company signed. Each company now gets
its own key pair on first use. The old global row (tenant_id NULL) is retired.

Revision ID: 033_saml_cert_per_company
Revises: 032_ai_approval_setting
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "033_saml_cert_per_company"
down_revision: str | None = "032_ai_approval_setting"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "saml_certificates",
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    op.execute("UPDATE saml_certificates SET retired_at = now() WHERE tenant_id IS NULL AND retired_at IS NULL")
    op.create_index(
        "uq_saml_certificates_active_tenant",
        "saml_certificates",
        ["tenant_id"],
        unique=True,
        postgresql_where=sa.text("retired_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_saml_certificates_active_tenant", table_name="saml_certificates")
    op.drop_column("saml_certificates", "tenant_id")
