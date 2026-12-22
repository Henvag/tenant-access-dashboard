"""Admin management of registered apps (OIDC clients) and per-user grants."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_admin
from app.auth.audit import record_app_event
from app.auth.rls import lock_tenant
from app.config import settings
from app.db import get_db
from app.billing.plans import limits_for_tenant
from app.domain import is_personal_workspace, normalize_workspace_domain
from app.models import (
    AccessPolicy,
    AppAccount,
    AppGrant,
    AuditEventType,
    OAuthClient,
    OAuthClientLookup,
    PendingAppGrant,
    ProvisionOutbox,
    User,
    UserRole,
)
from app.agents.secrets import encrypt_secret, key_hint
from app.oauth import connectors
from app.provisioning import service as provisioning
from app.provisioning.base import ProvisionError
from app.oauth.service import hash_secret, new_client_id, new_client_secret
from app.schemas.app import (
    AccountOut,
    AccountsOut,
    AppCreate,
    AppCreatedOut,
    AppOut,
    AppPatch,
    GrantsIn,
    GrantsOut,
    MyAppOut,
    ProvisionIn,
    SecretOut,
    SignoutIn,
)

router = APIRouter(prefix="/apps", tags=["apps"])


async def _grant_counts(db: AsyncSession, client_pks: list[UUID]) -> dict[UUID, int]:
    if not client_pks:
        return {}
    rows = await db.execute(
        select(AppGrant.client_pk, func.count())
        .where(AppGrant.client_pk.in_(client_pks))
        .group_by(AppGrant.client_pk)
    )
    counts = {pk: count for pk, count in rows.all()}
    pending_rows = await db.execute(
        select(PendingAppGrant.client_pk, func.count())
        .where(PendingAppGrant.client_pk.in_(client_pks))
        .group_by(PendingAppGrant.client_pk)
    )
    for pk, count in pending_rows.all():
        counts[pk] = counts.get(pk, 0) + count
    return counts


def _saml_fields(client: OAuthClient) -> dict:
    if not client.is_saml:
        return {"protocol": client.protocol}
    base = f"{settings.public_origin}/saml/{client.client_id}"
    return {
        "protocol": client.protocol,
        "saml_entity_id": client.saml_entity_id,
        "saml_acs_url": client.saml_acs_url,
        "saml_nameid": client.saml_nameid,
        "saml_sso_url": f"{base}/sso",
        "saml_issuer": f"{base}/metadata",
        "saml_metadata_url": f"{base}/metadata",
        "saml_certificate_url": f"{base}/certificate.pem",
    }


def _launch_url(client: OAuthClient) -> str | None:
    """SAML apps without their own start page open through us (IdP-initiated)."""
    if client.launch_url or not client.is_saml:
        return client.launch_url
    return f"/saml/{client.client_id}/launch"


def _sign_in_protocol(client: OAuthClient) -> str | None:
    """None for accounts-only apps (Zoom provisioning without sign-in)."""
    if client.is_saml:
        return "saml"
    return "oidc" if client.redirect_uris else None


def _to_out(client: OAuthClient, grant_count: int) -> AppOut:
    return AppOut(
        id=client.id,
        name=client.name,
        client_id=client.client_id,
        redirect_uris=list(client.redirect_uris),
        launch_url=client.launch_url,
        backchannel_logout_uri=client.backchannel_logout_uri,
        signout_kind=client.signout_kind,
        signout_base_url=client.signout_base_url,
        signout_key_hint=client.signout_key_hint,
        provision_kind=client.provision_kind,
        provision_key_hint=client.provision_key_hint,
        **_saml_fields(client),
        access_policy=client.access_policy,
        disabled=client.disabled,
        created_at=client.created_at,
        grant_count=grant_count,
    )


async def _load(db: AsyncSession, app_id: UUID, tenant_id: UUID) -> OAuthClient:
    client = await db.scalar(
        select(OAuthClient).where(OAuthClient.id == app_id, OAuthClient.tenant_id == tenant_id)
    )
    if client is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="app_not_found")
    return client


# ---------- everyone ----------


@router.get("/mine", response_model=list[MyAppOut])
async def my_apps(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> list[MyAppOut]:
    """Apps this user may launch: not disabled, and allowed by the access policy."""
    granted_pks = set(
        (await db.scalars(select(AppGrant.client_pk).where(AppGrant.user_id == user.id))).all()
    )
    clients = (
        await db.scalars(
            select(OAuthClient)
            .where(OAuthClient.tenant_id == user.tenant_id, OAuthClient.disabled_at.is_(None))
            .order_by(OAuthClient.name)
        )
    ).all()
    visible: list[MyAppOut] = []
    for client in clients:
        allowed = (
            client.access_policy == AccessPolicy.everyone
            or (client.access_policy == AccessPolicy.admins and user.role == UserRole.admin)
            or (client.access_policy == AccessPolicy.assigned and client.id in granted_pks)
        )
        if allowed:
            visible.append(
                MyAppOut(
                    id=client.id,
                    name=client.name,
                    launch_url=_launch_url(client),
                    protocol=_sign_in_protocol(client),
                    access_policy=client.access_policy,
                )
            )
    return visible


# ---------- admin ----------


@router.get("", response_model=list[AppOut])
async def list_apps(
    admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)
) -> list[AppOut]:
    clients = list(
        (
            await db.scalars(
                select(OAuthClient)
                .where(OAuthClient.tenant_id == admin.tenant_id)
                .order_by(OAuthClient.created_at)
            )
        ).all()
    )
    counts = await _grant_counts(db, [c.id for c in clients])
    return [_to_out(c, counts.get(c.id, 0)) for c in clients]


@router.post("", response_model=AppCreatedOut, status_code=status.HTTP_201_CREATED)
async def create_app(
    payload: AppCreate,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AppCreatedOut:
    # One at a time per company, or parallel requests would all pass the count below.
    await lock_tenant(db, admin.tenant_id)
    count = (
        await db.scalar(
            select(func.count())
            .select_from(OAuthClient)
            .where(OAuthClient.tenant_id == admin.tenant_id)
        )
        or 0
    )
    max_apps = limits_for_tenant(admin.tenant).max_apps if admin.tenant else 3
    if count >= max_apps:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="app_limit_reached")

    secret = new_client_secret()
    client = OAuthClient(
        tenant_id=admin.tenant_id,
        name=payload.name,
        client_id=new_client_id(),
        client_secret_hash=hash_secret(secret),
        redirect_uris=payload.redirect_uris,
        launch_url=payload.launch_url,
        backchannel_logout_uri=payload.backchannel_logout_uri,
        access_policy=payload.access_policy,
        protocol=payload.protocol,
        saml_entity_id=payload.saml_entity_id,
        saml_acs_url=payload.saml_acs_url,
        saml_nameid=payload.saml_nameid if payload.protocol == "saml" else None,
        created_by=admin.id,
    )
    db.add(client)
    await db.flush()
    db.add(OAuthClientLookup(client_id=client.client_id, tenant_id=admin.tenant_id))
    await record_app_event(
        db,
        tenant_id=admin.tenant_id,
        event_type=AuditEventType.app_created,
        email=admin.email,
        user_id=admin.id,
        idp=admin.idp,
        request=request,
        details={
            "app": client.name,
            "policy": client.access_policy.value,
            "protocol": client.protocol,
        },
    )
    out = _to_out(client, 0)
    await db.commit()
    return AppCreatedOut(**out.model_dump(), client_secret=secret)


@router.patch("/{app_id}", response_model=AppOut)
async def patch_app(
    app_id: UUID,
    payload: AppPatch,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AppOut:
    client = await _load(db, app_id, admin.tenant_id)
    saml_change = (
        payload.saml_entity_id is not None
        or payload.saml_acs_url is not None
        or payload.saml_nameid is not None
    )
    if saml_change and not client.is_saml:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="not_a_saml_app")
    if payload.redirect_uris is not None and client.is_saml:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="saml_no_redirects")
    if payload.saml_entity_id is not None:
        client.saml_entity_id = payload.saml_entity_id
    if payload.saml_acs_url is not None:
        client.saml_acs_url = payload.saml_acs_url
    if payload.saml_nameid is not None:
        client.saml_nameid = payload.saml_nameid
    if payload.name is not None:
        client.name = payload.name
    if payload.redirect_uris is not None:
        client.redirect_uris = payload.redirect_uris
    if payload.clear_launch_url:
        client.launch_url = None
    elif payload.launch_url is not None:
        client.launch_url = payload.launch_url
    if payload.clear_backchannel_logout_uri:
        client.backchannel_logout_uri = None
    elif payload.backchannel_logout_uri is not None:
        client.backchannel_logout_uri = payload.backchannel_logout_uri
    policy_changed = (
        payload.access_policy is not None and payload.access_policy != client.access_policy
    )
    if payload.access_policy is not None:
        client.access_policy = payload.access_policy
    if payload.disabled is not None:
        client.disabled_at = datetime.now(UTC) if payload.disabled else None
    await db.flush()
    if policy_changed:
        await provisioning.schedule_app(db, client)
    counts = await _grant_counts(db, [client.id])
    out = _to_out(client, counts.get(client.id, 0))
    await db.commit()
    return out


@router.put("/{app_id}/signout", response_model=AppOut)
async def set_signout(
    app_id: UUID,
    payload: SignoutIn,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AppOut:
    """Store an admin credential for the app, after checking that it works."""
    client = await _load(db, app_id, admin.tenant_id)
    secret = payload.secret.strip()
    try:
        base_url = connectors.clean_base_url(payload.base_url)
        await connectors.verify(connectors.Connector(payload.kind, base_url, secret))
    except connectors.ConnectorError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.code) from exc
    client.signout_kind = payload.kind
    client.signout_base_url = base_url
    client.signout_secret = encrypt_secret(secret)
    # Grafana's credential is username:password; show the username, never the password.
    client.signout_key_hint = (
        secret.split(":", 1)[0][:8] if payload.kind == "grafana" else key_hint(secret)
    )
    await db.flush()
    counts = await _grant_counts(db, [client.id])
    out = _to_out(client, counts.get(client.id, 0))
    await db.commit()
    return out


@router.delete("/{app_id}/signout", response_model=AppOut)
async def clear_signout(
    app_id: UUID,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AppOut:
    client = await _load(db, app_id, admin.tenant_id)
    client.signout_kind = None
    client.signout_base_url = None
    client.signout_secret = None
    client.signout_key_hint = None
    await db.flush()
    counts = await _grant_counts(db, [client.id])
    out = _to_out(client, counts.get(client.id, 0))
    await db.commit()
    return out


@router.put("/{app_id}/provisioning", response_model=AppOut)
async def set_provisioning(
    app_id: UUID,
    payload: ProvisionIn,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AppOut:
    """Store the app's provisioning keys after checking them, then check everyone."""
    client = await _load(db, app_id, admin.tenant_id)
    secret = payload.packed_secret()
    try:
        await provisioning.CONNECTORS[payload.kind].verify(secret)
    except ProvisionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.code) from exc
    client.provision_kind = payload.kind
    client.provision_secret = encrypt_secret(secret)
    client.provision_key_hint = key_hint(payload.key)
    await db.flush()
    await provisioning.schedule_app(db, client)
    counts = await _grant_counts(db, [client.id])
    out = _to_out(client, counts.get(client.id, 0))
    await db.commit()
    return out


@router.delete("/{app_id}/provisioning", response_model=AppOut)
async def clear_provisioning(
    app_id: UUID,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AppOut:
    """Stop managing accounts. Accounts already in the app stay as they are."""
    client = await _load(db, app_id, admin.tenant_id)
    client.provision_kind = None
    client.provision_secret = None
    client.provision_key_hint = None
    await db.execute(delete(AppAccount).where(AppAccount.client_pk == client.id))
    await db.flush()
    counts = await _grant_counts(db, [client.id])
    out = _to_out(client, counts.get(client.id, 0))
    await db.commit()
    return out


@router.post("/{app_id}/provisioning/sync", response_model=AccountsOut)
async def sync_provisioning(
    app_id: UUID,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AccountsOut:
    """Check everyone again now, including accounts that failed."""
    client = await _load(db, app_id, admin.tenant_id)
    if not provisioning.is_enabled(client):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="provision_not_set_up")
    await provisioning.schedule_app(db, client)
    out = await _accounts(db, client)
    await db.commit()
    return out


@router.get("/{app_id}/accounts", response_model=AccountsOut)
async def list_accounts(
    app_id: UUID,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AccountsOut:
    client = await _load(db, app_id, admin.tenant_id)
    return await _accounts(db, client)


async def _accounts(db: AsyncSession, client: OAuthClient) -> AccountsOut:
    rows = (
        await db.scalars(
            select(AppAccount)
            .where(AppAccount.client_pk == client.id)
            .order_by(AppAccount.email)
        )
    ).all()
    due = dict(
        (
            await db.execute(
                select(ProvisionOutbox.account_id, ProvisionOutbox.next_attempt_at).where(
                    ProvisionOutbox.account_id.in_([r.id for r in rows])
                )
            )
        ).tuples().all()
    ) if rows else {}
    now = datetime.now(UTC)
    # An invitation is always queued for its next daily look; that isn't work waiting.
    queued = {
        r.id
        for r in rows
        if r.id in due and (r.status != provisioning.INVITED or r.last_error or due[r.id] <= now)
    }
    return AccountsOut(
        accounts=[
            AccountOut(
                email=r.email,
                user_id=r.user_id,
                status=r.status,
                last_error=r.last_error,
                synced_at=r.synced_at,
                queued=r.id in queued,
            )
            for r in rows
        ]
    )


@router.delete("/{app_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_app(
    app_id: UUID,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Response:
    client = await _load(db, app_id, admin.tenant_id)
    name = client.name
    lookup = await db.scalar(
        select(OAuthClientLookup).where(OAuthClientLookup.client_id == client.client_id)
    )
    if lookup is not None:
        await db.delete(lookup)
    await db.delete(client)
    await record_app_event(
        db,
        tenant_id=admin.tenant_id,
        event_type=AuditEventType.app_deleted,
        email=admin.email,
        user_id=admin.id,
        idp=admin.idp,
        request=request,
        details={"app": name},
    )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{app_id}/rotate-secret", response_model=SecretOut)
async def rotate_secret(
    app_id: UUID,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> SecretOut:
    client = await _load(db, app_id, admin.tenant_id)
    secret = new_client_secret()
    client.client_secret_hash = hash_secret(secret)
    await db.commit()
    return SecretOut(client_secret=secret)


def _normalize_grant_email(raw: str, workspace_domain: str) -> str:
    email = raw.strip().lower()
    if "@" not in email or len(email) > 320:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid_email")
    local, _, domain = email.partition("@")
    if not local or not domain:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid_email")
    try:
        normalized = normalize_workspace_domain(domain)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid_email") from None
    email = f"{local}@{normalized}"
    # A private (Gmail/Outlook) workspace has exactly one possible member.
    expected = email if is_personal_workspace(workspace_domain) else normalized
    if expected != workspace_domain:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="email_domain_mismatch")
    return email


@router.get("/{app_id}/grants", response_model=GrantsOut)
async def list_grants(
    app_id: UUID,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> GrantsOut:
    client = await _load(db, app_id, admin.tenant_id)
    user_ids = list(
        (await db.scalars(select(AppGrant.user_id).where(AppGrant.client_pk == client.id))).all()
    )
    pending = list(
        (
            await db.scalars(
                select(PendingAppGrant.email).where(PendingAppGrant.client_pk == client.id)
            )
        ).all()
    )
    return GrantsOut(user_ids=sorted(user_ids, key=str), pending_emails=sorted(pending))


async def _add_grant(
    db: AsyncSession,
    *,
    admin: User,
    client: OAuthClient,
    target: User,
    request: Request,
    via: str | None = None,
) -> None:
    db.add(
        AppGrant(
            tenant_id=admin.tenant_id,
            client_pk=client.id,
            user_id=target.id,
            granted_by=admin.id,
        )
    )
    await record_app_event(
        db,
        tenant_id=admin.tenant_id,
        event_type=AuditEventType.app_access_granted,
        email=target.email,
        user_id=target.id,
        idp=admin.idp,
        request=request,
        details={"app": client.name, "by": admin.email, **({"via": via} if via else {})},
    )


async def _drop_grant(
    db: AsyncSession,
    *,
    admin: User,
    client: OAuthClient,
    grant: AppGrant,
    target: User | None,
    request: Request,
    via: str | None = None,
) -> None:
    await db.delete(grant)
    await record_app_event(
        db,
        tenant_id=admin.tenant_id,
        event_type=AuditEventType.app_access_revoked,
        email=target.email if target else "unknown",
        user_id=target.id if target else None,
        idp=admin.idp,
        request=request,
        details={"app": client.name, "by": admin.email, **({"via": via} if via else {})},
    )


async def change_person_grant(
    db: AsyncSession,
    *,
    admin: User,
    client: OAuthClient,
    target: User,
    granted: bool,
    request: Request,
    via: str,
) -> None:
    """Give or remove one person's access to an app, as an approved AI request. ``via``
    names the AI tool that asked, for the audit log. Does nothing if it is already so."""
    grant = await db.scalar(
        select(AppGrant).where(AppGrant.client_pk == client.id, AppGrant.user_id == target.id)
    )
    if granted == (grant is not None):
        return
    if grant is None:
        await _add_grant(
            db, admin=admin, client=client, target=target, request=request, via=via
        )
    else:
        await _drop_grant(
            db, admin=admin, client=client, grant=grant, target=target, request=request, via=via
        )
    await provisioning.schedule_person(db, target, [client])


@router.put("/{app_id}/grants", response_model=GrantsOut)
async def set_grants(
    app_id: UUID,
    payload: GrantsIn,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> GrantsOut:
    """Replace assigned users and pending emails. Adds/removes are audited."""
    client = await _load(db, app_id, admin.tenant_id)
    tenant = admin.tenant
    workspace_domain = tenant.workspace_domain if tenant is not None else ""
    if not workspace_domain:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="tenant_missing")

    wanted = set(payload.user_ids)
    wanted_emails = {_normalize_grant_email(e, workspace_domain) for e in payload.emails}

    # Only users in this tenant can be granted (explicit filter on top of RLS).
    users = {
        u.id: u for u in (
            await db.scalars(
                select(User).where(User.tenant_id == admin.tenant_id, User.id.in_(wanted))
            )
        ).all()
    } if wanted else {}
    unknown = wanted - set(users)
    if unknown:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="user_not_found")

    # If an email already belongs to a user in the tenant, promote to a real grant.
    if wanted_emails:
        existing_by_email = {
            u.email: u
            for u in (
                await db.scalars(
                    select(User).where(
                        User.tenant_id == admin.tenant_id, User.email.in_(wanted_emails)
                    )
                )
            ).all()
        }
        for email, user in existing_by_email.items():
            wanted.add(user.id)
            users[user.id] = user
            wanted_emails.discard(email)

    existing = {
        g.user_id: g
        for g in (await db.scalars(select(AppGrant).where(AppGrant.client_pk == client.id))).all()
    }

    for user_id in wanted - set(existing):
        await _add_grant(db, admin=admin, client=client, target=users[user_id], request=request)

    removed_ids = set(existing) - wanted
    if removed_ids:
        removed_users = {
            u.id: u
            for u in (
                await db.scalars(
                    select(User).where(
                        User.tenant_id == admin.tenant_id, User.id.in_(removed_ids)
                    )
                )
            ).all()
        }
        for user_id in removed_ids:
            await _drop_grant(
                db,
                admin=admin,
                client=client,
                grant=existing[user_id],
                target=removed_users.get(user_id),
                request=request,
            )

    for user_id in (wanted - set(existing)) | removed_ids:
        target = users.get(user_id) or (removed_users.get(user_id) if removed_ids else None)
        if target is not None:
            await provisioning.schedule_person(db, target, [client])

    existing_pending = {
        p.email: p
        for p in (
            await db.scalars(
                select(PendingAppGrant).where(PendingAppGrant.client_pk == client.id)
            )
        ).all()
    }
    for email in wanted_emails - set(existing_pending):
        db.add(
            PendingAppGrant(
                tenant_id=admin.tenant_id,
                client_pk=client.id,
                email=email,
                granted_by=admin.id,
            )
        )
        await record_app_event(
            db,
            tenant_id=admin.tenant_id,
            event_type=AuditEventType.app_access_granted,
            email=email,
            user_id=None,
            idp=admin.idp,
            request=request,
            details={"app": client.name, "by": admin.email, "pending": True},
        )

    for email in set(existing_pending) - wanted_emails:
        await db.delete(existing_pending[email])
        await record_app_event(
            db,
            tenant_id=admin.tenant_id,
            event_type=AuditEventType.app_access_revoked,
            email=email,
            user_id=None,
            idp=admin.idp,
            request=request,
            details={"app": client.name, "by": admin.email, "pending": True},
        )

    for email in wanted_emails ^ set(existing_pending):
        await provisioning.schedule_email(db, client, email)

    await db.commit()
    return GrantsOut(
        user_ids=sorted(wanted, key=str),
        pending_emails=sorted(wanted_emails),
    )
