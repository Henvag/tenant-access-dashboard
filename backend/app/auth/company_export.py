"""Everything stored for one company, as a ZIP the owner can download.

One CSV file per kind of data, plus company.json, the logo and a README. Meant for a
company that is leaving, answering a request from one of its people, or keeping a copy.
The columns are listed by hand so a secret never slips in when a table grows; keys and
secrets are named in ``NOT_EXPORTED`` and the README instead.

A new table with a ``tenant_id`` must be added to ``EXPORTED`` or ``NOT_EXPORTED``
(tests/test_company_export.py fails otherwise).

Audit events are included in full, also those older than the plan shows: the company
is the controller of its data and may have all of it.
"""

from __future__ import annotations

import csv
import io
import json
import tempfile
import zipfile
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import IO
from uuid import UUID

from sqlalchemy import Select, literal, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.csv_safe import csv_safe
from app.models import (
    AiToolRequest,
    AiToolToken,
    AppAccount,
    AppGrant,
    AuditEvent,
    OAuthClient,
    PartnerInvite,
    PendingAppGrant,
    Tenant,
    TenantDomain,
    User,
    WebhookDelivery,
    WebhookEndpoint,
)

# Rows fetched at a time, so a long audit log never sits in memory at once.
BATCH = 1000
# The archive moves to a temporary file on disk past this size.
SPOOL_BYTES = 5_000_000

EXPORTED = frozenset(
    {
        "users",
        "oauth_clients",
        "app_grants",
        "pending_app_grants",
        "app_accounts",
        "tenant_domains",
        "partner_invites",
        "webhook_endpoints",
        "webhook_deliveries",
        "ai_tool_tokens",
        "ai_tool_requests",
        "audit_events",
    }
)
NOT_EXPORTED = {
    "company_invite_tokens": "A working join link: whoever holds it can use it.",
    "identity_memberships": "Same people and account ids as people.csv.",
    "mcp_auth_codes": "Hashed sign-in codes that live for minutes.",
    "oauth_client_lookup": "Same client ids as apps.csv.",
    "oauth_codes": "Hashed sign-in codes that live for a minute.",
    "provision_outbox": "Queue of ids and due times.",
    "saml_certificates": "Private signing keys.",
    "webhook_outbox": "Queue of ids and due times.",
}

README = """\
Tenant Access: data stored for {name} ({domain})
Made {made} (UTC). All times in the files are UTC.

company.json            The company, its plan and its settings
people.csv              Everyone with an account, and outside admins
apps.csv                Connected apps and their sign-in settings
app-access.csv          Who was given access to which app
app-accounts.csv        Accounts Tenant Access manages inside apps
domains.csv             Extra email domains
outside-admins.csv      Invites sent to outside admins
webhooks.csv            Webhook addresses
webhook-deliveries.csv  Webhook deliveries, last 30 days
ai-tools.csv            Connected AI tools
ai-tool-requests.csv    Changes AI tools asked for
audit-log.csv           Every stored audit event, oldest first

Left out on purpose: secrets and keys (app secrets, AI keys, webhook signing secrets,
access tokens, signing certificates), the invite link, and short-lived sign-in codes.
Passwords and Ask conversations are never stored. Payment records are at Stripe.
A cell that starts with = + - or @ has a ' in front, so spreadsheets don't run it.

---

Tenant Access: opplysninger lagret for {name} ({domain})
Laget {made} (UTC). Alle tidspunkter i filene er i UTC.

company.json            Selskapet, planen og innstillingene
people.csv              Alle med konto, og eksterne administratorer
apps.csv                Tilkoblede apper og innloggingsoppsettet deres
app-access.csv          Hvem som har fått tilgang til hvilken app
app-accounts.csv        Kontoer Tenant Access styrer inne i apper
domains.csv             Ekstra e-postdomener
outside-admins.csv      Invitasjoner til eksterne administratorer
webhooks.csv            Webhook-adresser
webhook-deliveries.csv  Webhook-leveringer, siste 30 dager
ai-tools.csv            Tilkoblede KI-verktøy
ai-tool-requests.csv    Endringer KI-verktøy har bedt om
audit-log.csv           Alle lagrede revisjonshendelser, eldste først

Utelatt med vilje: hemmeligheter og nøkler (apphemmeligheter, KI-nøkler,
signeringsnøkler for webhooks, tilgangsnøkler, signeringssertifikater),
invitasjonslenken og kortlivede innloggingskoder. Passord og samtaler i Spør lagres
aldri. Betalingsopplysninger ligger hos Stripe.
En celle som starter med = + - eller @ har ' foran, så regneark ikke kjører den.
"""


def _queries(tenant_id: UUID) -> dict[str, Select]:
    """File name -> query. The column labels become the CSV header."""
    person, other, third = aliased(User), aliased(User), aliased(User)

    def access(model, email, status: str):
        return (
            select(
                OAuthClient.name.label("app"),
                email.label("email"),
                literal(status).label("status"),
                other.email.label("granted_by"),
                model.created_at.label("granted_at"),
            )
            .join(OAuthClient, OAuthClient.id == model.client_pk)
            .outerjoin(other, other.id == model.granted_by)
            .where(model.tenant_id == tenant_id)
        )

    granted = access(AppGrant, person.email, "active").join(person, person.id == AppGrant.user_id)
    waiting = access(PendingAppGrant, PendingAppGrant.email, "waiting_for_first_sign_in")

    return {
        "people.csv": select(
            User.id,
            User.email,
            User.display_name.label("name"),
            User.role,
            User.external.label("outside_admin"),
            User.idp.label("sign_in_provider"),
            User.oidc_sub.label("provider_account_id"),
            User.last_login_at.label("last_sign_in"),
            User.disabled_at.label("switched_off_at"),
        )
        .where(User.tenant_id == tenant_id)
        .order_by(User.email),
        "apps.csv": select(
            OAuthClient.name,
            OAuthClient.client_id,
            OAuthClient.protocol,
            OAuthClient.access_policy.label("who_can_open"),
            OAuthClient.redirect_uris,
            OAuthClient.launch_url,
            OAuthClient.backchannel_logout_uri,
            OAuthClient.saml_entity_id,
            OAuthClient.saml_acs_url,
            OAuthClient.saml_nameid,
            OAuthClient.signout_kind,
            OAuthClient.signout_base_url,
            OAuthClient.provision_kind,
            other.email.label("created_by"),
            OAuthClient.created_at,
            OAuthClient.disabled_at,
        )
        .outerjoin(other, other.id == OAuthClient.created_by)
        .where(OAuthClient.tenant_id == tenant_id)
        .order_by(OAuthClient.name),
        "app-access.csv": granted.union_all(waiting).order_by("app", "email"),
        "app-accounts.csv": select(
            OAuthClient.name.label("app"),
            AppAccount.email,
            AppAccount.remote_id.label("account_id_in_app"),
            AppAccount.status,
            AppAccount.last_error,
            AppAccount.synced_at,
            AppAccount.created_at,
        )
        .join(OAuthClient, OAuthClient.id == AppAccount.client_pk)
        .where(AppAccount.tenant_id == tenant_id)
        .order_by(OAuthClient.name, AppAccount.email),
        "domains.csv": select(
            TenantDomain.domain,
            TenantDomain.verified_at,
            TenantDomain.last_checked_at,
            other.email.label("added_by"),
            TenantDomain.created_at,
        )
        .outerjoin(other, other.id == TenantDomain.created_by)
        .where(TenantDomain.tenant_id == tenant_id)
        .order_by(TenantDomain.domain),
        "outside-admins.csv": select(
            PartnerInvite.email,
            other.email.label("invited_by"),
            PartnerInvite.created_at.label("invited_at"),
            PartnerInvite.expires_at,
            PartnerInvite.accepted_at,
        )
        .outerjoin(other, other.id == PartnerInvite.created_by)
        .where(PartnerInvite.tenant_id == tenant_id)
        .order_by(PartnerInvite.created_at),
        "webhooks.csv": select(
            WebhookEndpoint.id,
            WebhookEndpoint.url,
            WebhookEndpoint.event_types,
            WebhookEndpoint.enabled,
            other.email.label("added_by"),
            WebhookEndpoint.created_at,
        )
        .outerjoin(other, other.id == WebhookEndpoint.created_by)
        .where(WebhookEndpoint.tenant_id == tenant_id)
        .order_by(WebhookEndpoint.created_at),
        "webhook-deliveries.csv": select(
            WebhookDelivery.endpoint_id.label("webhook_id"),
            WebhookDelivery.event_type,
            WebhookDelivery.status,
            WebhookDelivery.attempts,
            WebhookDelivery.response_status,
            WebhookDelivery.last_error,
            WebhookDelivery.last_attempt_at,
            WebhookDelivery.created_at,
            WebhookDelivery.payload,
        )
        .where(WebhookDelivery.tenant_id == tenant_id)
        .order_by(WebhookDelivery.created_at),
        "ai-tools.csv": select(
            AiToolToken.name,
            person.email.label("acts_as"),
            AiToolToken.can_write,
            AiToolToken.allowed_tools,
            AiToolToken.created_at,
            AiToolToken.expires_at,
            AiToolToken.last_used_at,
            AiToolToken.revoked_at,
        )
        .join(person, person.id == AiToolToken.user_id)
        .where(AiToolToken.tenant_id == tenant_id)
        .order_by(AiToolToken.created_at),
        "ai-tool-requests.csv": select(
            AiToolRequest.token_name.label("ai_tool"),
            AiToolRequest.action,
            person.email.label("person"),
            OAuthClient.name.label("app"),
            other.email.label("requested_by"),
            AiToolRequest.status,
            third.email.label("decided_by"),
            AiToolRequest.created_at,
            AiToolRequest.expires_at,
            AiToolRequest.decided_at,
        )
        .join(person, person.id == AiToolRequest.target_user_id)
        .outerjoin(OAuthClient, OAuthClient.id == AiToolRequest.client_pk)
        .outerjoin(other, other.id == AiToolRequest.requested_by_id)
        .outerjoin(third, third.id == AiToolRequest.decided_by_id)
        .where(AiToolRequest.tenant_id == tenant_id)
        .order_by(AiToolRequest.created_at),
        "audit-log.csv": select(
            AuditEvent.created_at,
            AuditEvent.event_type,
            AuditEvent.email,
            User.display_name.label("name"),
            AuditEvent.idp.label("sign_in_provider"),
            AuditEvent.error_code,
            AuditEvent.ip_address,
            AuditEvent.user_agent.label("browser"),
            AuditEvent.details,
            AuditEvent.chain_seq,
            AuditEvent.chain_hash,
        )
        .outerjoin(User, User.id == AuditEvent.user_id)
        .where(AuditEvent.tenant_id == tenant_id)
        .order_by(AuditEvent.created_at, AuditEvent.chain_seq),
    }


def _utc(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat() if value is not None else None


def _cell(value: object) -> str:
    if isinstance(value, datetime):
        return _utc(value) or ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, dict | list):
        return csv_safe(json.dumps(value, ensure_ascii=False, sort_keys=True))
    return csv_safe(getattr(value, "value", value))


async def _write_csv(
    archive: zipfile.ZipFile, name: str, header: list[str], batches: AsyncIterator, now: datetime
) -> int:
    count = 0
    # Given a name alone, open() dates the file 1980.
    entry = zipfile.ZipInfo(name, date_time=now.timetuple()[:6])
    entry.compress_type = zipfile.ZIP_DEFLATED
    with archive.open(entry, "w") as raw:
        # utf-8-sig: Excel needs the marker to read æ, ø and å.
        with io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as out:
            writer = csv.writer(out)
            writer.writerow(header)
            async for rows in batches:
                writer.writerows([_cell(value) for value in row] for row in rows)
                count += len(rows)
    return count


def _company(tenant: Tenant, owner_email: str | None) -> dict:
    return {
        "name": tenant.name,
        "domain": tenant.workspace_domain,
        "created_at": _utc(tenant.created_at),
        "owner": owner_email,
        "plan": tenant.plan.value,
        "plan_expires_at": _utc(tenant.plan_expires_at),
        "stripe_customer_id": tenant.stripe_customer_id,
        "stripe_subscription_id": tenant.stripe_subscription_id,
        "company_accounts_only": tenant.require_managed_accounts,
        "ai_deactivation_needs_approval": tenant.ai_approval_required,
        "ask": {
            "enabled": tenant.ask_enabled,
            "own_ai_key": tenant.ask_secret is not None,
            "model": tenant.ask_model,
            "last_used_day": tenant.ask_usage_day.isoformat() if tenant.ask_usage_day else None,
            "questions_that_day": tenant.ask_usage_count,
        },
    }


async def build_export(
    session: AsyncSession, tenant: Tenant, *, now: datetime
) -> tuple[IO[bytes], dict[str, int]]:
    """The ZIP, open at its start (the caller closes it), and rows per file.

    RLS must already be set for the company.
    """
    spool = tempfile.SpooledTemporaryFile(max_size=SPOOL_BYTES)
    try:
        counts: dict[str, int] = {}
        owner_email = await session.scalar(
            select(User.email).where(User.id == tenant.owner_user_id, User.tenant_id == tenant.id)
        )
        with zipfile.ZipFile(spool, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(
                "README.txt",
                README.format(
                    name=tenant.name,
                    domain=tenant.workspace_domain,
                    made=now.strftime("%Y-%m-%d %H:%M"),
                ),
            )
            archive.writestr(
                "company.json",
                json.dumps(_company(tenant, owner_email), ensure_ascii=False, indent=2),
            )
            if tenant.logo_bytes and tenant.logo_media_type:
                kind = tenant.logo_media_type.removeprefix("image/").removesuffix("+xml")
                archive.writestr(f"logo.{kind}", bytes(tenant.logo_bytes))
            for name, query in _queries(tenant.id).items():
                result = await session.stream(query.execution_options(yield_per=BATCH))
                counts[name] = await _write_csv(
                    archive, name, list(result.keys()), result.partitions(), now
                )
        spool.seek(0)
        return spool, counts
    except BaseException:
        spool.close()
        raise
