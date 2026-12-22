from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.partners import remember_membership
from app.auth.rls import set_tenant_rls
from app.billing.plans import limits_for_tenant
from app.domain import normalize_workspace_domain, workspace_key_for_email
from app.models import AppGrant, PendingAppGrant, Tenant, TenantDomain, User, UserRole
from app.models.user import IdentityProvider


class LoginError(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def workspace_domain_from_claims(email: str, hosted_domain: str | None) -> str:
    """Tenant key for a verified email: its domain, or the address for Gmail/Outlook."""
    if "@" not in email:
        raise LoginError("missing_claims")
    email_domain = email.rsplit("@", 1)[1].lower()
    if hosted_domain:
        hosted = hosted_domain.strip().lower()
        if hosted != email_domain:
            raise LoginError("domain_mismatch")
        try:
            return normalize_workspace_domain(hosted)
        except ValueError:
            raise LoginError("invalid_domain") from None
    try:
        return workspace_key_for_email(email)
    except ValueError:
        raise LoginError("invalid_domain") from None


async def find_tenant_for_domain(
    session: AsyncSession, domain: str, *, for_update: bool = False
) -> Tenant | None:
    """The company a sign-in domain belongs to: its primary domain, or one it verified by DNS."""
    query = select(Tenant).where(Tenant.workspace_domain == domain)
    if for_update:
        query = query.with_for_update()
    tenant = await session.scalar(query)
    if tenant is not None:
        return tenant
    query = (
        select(Tenant)
        .join(TenantDomain, TenantDomain.tenant_id == Tenant.id)
        .where(TenantDomain.domain == domain, TenantDomain.verified_at.is_not(None))
    )
    if for_update:
        query = query.with_for_update(of=Tenant)
    return await session.scalar(query)


def is_managed_account(idp: IdentityProvider, claims: dict) -> bool:
    """True for accounts the company's IT controls.

    Google: a Workspace account carries ``hd``. A personal Google account can
    use any address it can receive mail on, so it has no ``hd``.
    Microsoft: any work account (its directory verified the domain, see
    ``microsoft_verified_email``); personal Microsoft accounts are not managed.
    """
    if idp == IdentityProvider.google:
        return bool((claims.get("hd") or "").strip())
    tid = str(claims.get("tid") or "")
    return bool(tid) and tid != MICROSOFT_CONSUMER_TENANT_ID


# Personal Microsoft accounts (outlook.com, hotmail.com, ...) all sign in from
# this one Entra tenant, and Microsoft verifies their email addresses.
MICROSOFT_CONSUMER_TENANT_ID = "9188040d-6c67-4c5b-b112-36a304b66dad"


def _claim_is_true(value: object) -> bool:
    return value is True or (isinstance(value, str) and value.lower() in {"true", "1"}) or value == 1


def google_verified_email(claims: dict) -> str | None:
    """Google's email, only when Google says it is verified."""
    if not _claim_is_true(claims.get("email_verified")):
        return None
    email = (claims.get("email") or "").strip().lower()
    return email if "@" in email else None


def microsoft_verified_email(claims: dict) -> str | None:
    """Microsoft's email, only when we can trust that it belongs to the user.

    With the multi-tenant /common endpoint, anyone can create an Entra
    directory and set any address as a user's email or UPN, so those claims
    alone prove nothing (the "nOAuth" pattern). Accept:
    - personal Microsoft accounts, whose addresses Microsoft verifies, and
    - work accounts whose token carries ``xms_edov`` = true, meaning the
      email domain is verified by the directory that issued the token.
    """
    tid = str(claims.get("tid") or "")
    if not tid or claims.get("iss") != f"https://login.microsoftonline.com/{tid}/v2.0":
        return None
    if tid == MICROSOFT_CONSUMER_TENANT_ID:
        email = email_from_oidc_claims(claims)
        return email or None
    if not _claim_is_true(claims.get("xms_edov")):
        return None
    email = (claims.get("email") or "").strip().lower()
    return email if "@" in email else None


def email_from_oidc_claims(claims: dict) -> str:
    email = (claims.get("email") or "").strip().lower()
    if email and "@" in email:
        return email
    preferred = (claims.get("preferred_username") or "").strip().lower()
    if preferred and "@" in preferred:
        return preferred
    return ""


async def _fulfill_pending_app_grants(session: AsyncSession, user: User) -> bool:
    """Turn pending email grants into real AppGrant rows on first login. True if any."""
    pending = list(
        (
            await session.scalars(
                select(PendingAppGrant).where(PendingAppGrant.email == user.email)
            )
        ).all()
    )
    if not pending:
        return False
    existing_client_pks = set(
        (
            await session.scalars(
                select(AppGrant.client_pk).where(AppGrant.user_id == user.id)
            )
        ).all()
    )
    for row in pending:
        if row.client_pk not in existing_client_pks:
            session.add(
                AppGrant(
                    tenant_id=user.tenant_id,
                    client_pk=row.client_pk,
                    user_id=user.id,
                    granted_by=row.granted_by,
                )
            )
            existing_client_pks.add(row.client_pk)
        await session.delete(row)
    return True


async def upsert_user_from_oidc(
    session: AsyncSession,
    *,
    email: str,
    idp: IdentityProvider,
    oidc_sub: str,
    display_name: str | None,
    hosted_domain: str | None,
    new_tenant_name: str | None = None,
    managed_account: bool = True,
) -> User:
    """Sign in a user whose email the caller has already verified with the IdP.

    ``new_tenant_name`` is set when the person chose "Register company": if no
    tenant exists for their verified domain yet, it is created and they become
    its owner. Nobody can register a domain they cannot sign in with.

    ``managed_account`` says whether the IdP account is company-managed (see
    ``is_managed_account``); companies can require it.
    """
    domain = workspace_domain_from_claims(email, hosted_domain)
    tenant = await find_tenant_for_domain(session, domain, for_update=True)
    if tenant is None:
        if not new_tenant_name:
            raise LoginError("no_tenant")
        tenant = Tenant(name=new_tenant_name, workspace_domain=domain)
        session.add(tenant)
        await session.flush()

    elif tenant.require_managed_accounts and not managed_account:
        raise LoginError("managed_account_required")

    await set_tenant_rls(session, tenant.id)

    user = await session.scalar(
        select(User).where(
            User.tenant_id == tenant.id, User.idp == idp, User.oidc_sub == oidc_sub
        )
    )
    if user is None:
        # Never attach a new identity to an existing account by email alone:
        # a different subject or provider claiming the same address is how
        # unverified-email takeovers (nOAuth) work. Keep the first identity.
        existing = await session.scalar(
            select(User).where(User.tenant_id == tenant.id, User.email == email)
        )
        if existing is not None:
            raise LoginError("identity_conflict")

    now = datetime.now(UTC)
    is_new = user is None
    if user is None:
        user_count = (
            await session.scalar(
                select(func.count()).select_from(User).where(User.tenant_id == tenant.id)
            )
            or 0
        )
        # Outside admins (partner mode) don't use the company's seats.
        seats_used = (
            await session.scalar(
                select(func.count())
                .select_from(User)
                .where(User.tenant_id == tenant.id, User.external.is_(False))
            )
            or 0
        )
        max_users = limits_for_tenant(tenant).max_users
        if seats_used >= max_users:
            raise LoginError("seat_limit_reached")
        user = User(
            tenant_id=tenant.id,
            email=email,
            idp=idp,
            oidc_sub=oidc_sub,
            role=UserRole.admin if user_count == 0 else UserRole.user,
            display_name=display_name,
            last_login_at=now,
        )
        session.add(user)
        await session.flush()
        if user_count == 0:
            tenant.owner_user_id = user.id
    else:
        if user.disabled_at is not None:
            raise LoginError("user_disabled")
        user.email = email
        user.display_name = display_name
        user.last_login_at = now

    # Heal tenants whose owner was never set (e.g. 007 backfill blocked by FORCE RLS).
    if tenant.owner_user_id is None and user.role == UserRole.admin:
        tenant.owner_user_id = user.id

    fulfilled = await _fulfill_pending_app_grants(session, user)
    if is_new or fulfilled:
        # Accounts in apps with provisioning (Slack, Zoom) follow the new access.
        from app.provisioning.service import schedule_person

        await schedule_person(session, user)
    await remember_membership(session, user)
    return user


def write_login_session(session_data: dict, user: User) -> None:
    # Keep a parked app sign-in (OpenID Connect or SAML) across re-login so SSO can resume.
    from app.oauth.pending import PENDING_KEYS

    pending = {key: session_data[key] for key in PENDING_KEYS if session_data.get(key)}
    session_data.clear()
    session_data["user_id"] = str(user.id)
    session_data["tenant_id"] = str(user.tenant_id)
    session_data["role"] = user.role.value
    session_data.update(pending)


def read_login_session(session_data: dict) -> tuple[UUID, UUID] | None:
    user_id = session_data.get("user_id")
    tenant_id = session_data.get("tenant_id")
    if not user_id or not tenant_id:
        return None
    try:
        return UUID(user_id), UUID(tenant_id)
    except ValueError:
        return None
