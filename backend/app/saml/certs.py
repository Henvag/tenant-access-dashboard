"""The key pair and self-signed certificate a company's SAML responses are signed with.

One per company, made on first use, stored in Postgres (Render disks are
ephemeral) and cached in-process. A shared certificate would let an app that
checks only the signature accept a response signed for another company. Admins
paste it into each app once, so it lives ten years and does not rotate with the
OpenID Connect keys in app/oauth/keys.py.

Creating it commits, which ends the transaction-local RLS setting, so this scopes
the transaction to the company again before returning.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.rls import set_tenant_rls
from app.models import SamlCertificate

_VALIDITY = timedelta(days=3650)


@dataclass(frozen=True)
class SigningCert:
    private_pem: str
    certificate_pem: str

    @property
    def certificate_b64(self) -> str:
        """The certificate body without PEM armour, as metadata and Slack want it."""
        lines = self.certificate_pem.strip().splitlines()
        return "".join(line for line in lines if not line.startswith("-----"))


_cached: dict[UUID, SigningCert] = {}


def _generate() -> SamlCertificate:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Tenant Access SAML")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + _VALIDITY)
        .sign(key, hashes.SHA256())
    )
    return SamlCertificate(
        private_pem=key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode(),
        certificate_pem=cert.public_bytes(serialization.Encoding.PEM).decode(),
    )


async def _active(db: AsyncSession, tenant_id: UUID) -> SamlCertificate | None:
    return await db.scalar(
        select(SamlCertificate).where(
            SamlCertificate.tenant_id == tenant_id, SamlCertificate.retired_at.is_(None)
        )
    )


async def signing_cert(db: AsyncSession, tenant_id: UUID) -> SigningCert:
    cached = _cached.get(tenant_id)
    if cached is not None:
        return cached
    row = await _active(db, tenant_id)
    if row is None:
        fresh = _generate()
        # Two first requests at once: the unique index keeps one, both read it back.
        await db.execute(
            pg_insert(SamlCertificate)
            .values(
                id=uuid4(),
                tenant_id=tenant_id,
                private_pem=fresh.private_pem,
                certificate_pem=fresh.certificate_pem,
            )
            .on_conflict_do_nothing(
                index_elements=["tenant_id"], index_where=SamlCertificate.retired_at.is_(None)
            )
        )
        await db.commit()
        await set_tenant_rls(db, tenant_id)
        row = await _active(db, tenant_id)
        assert row is not None
    signing = SigningCert(private_pem=row.private_pem, certificate_pem=row.certificate_pem)
    _cached[tenant_id] = signing
    return signing


def reset_cache() -> None:
    """Test hook."""
    _cached.clear()
