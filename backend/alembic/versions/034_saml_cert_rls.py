"""Row-level security on saml_certificates.

Each row holds one company's SAML signing private key. Every read and write goes
through app/saml/certs.py after the SAML client lookup has set the company's RLS
scope, so the table can take the same FORCE RLS policy as the other company tables.
The retired global row (tenant_id NULL) matches no company and is hidden.

Tables checked and deliberately left without RLS (see docs/handbook/05-security.md):
company_invite_tokens and partner_invites are looked up before any company is known
(by token, by verified email at sign-in); webhook_outbox and provision_outbox are
read by the background workers without a company and updated across companies in
one transaction.

Revision ID: 034_saml_cert_rls
Revises: 033_saml_cert_per_company
Create Date: 2026-12-04
"""

from collections.abc import Sequence

from alembic import op

revision: str = "034_saml_cert_rls"
down_revision: str | None = "033_saml_cert_per_company"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_PREDICATE = "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"


def upgrade() -> None:
    op.execute("ALTER TABLE saml_certificates ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE saml_certificates FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY saml_certificates_tenant_isolation ON saml_certificates
        USING ({TENANT_PREDICATE})
        WITH CHECK ({TENANT_PREDICATE})
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS saml_certificates_tenant_isolation ON saml_certificates")
    op.execute("ALTER TABLE saml_certificates NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE saml_certificates DISABLE ROW LEVEL SECURITY")
