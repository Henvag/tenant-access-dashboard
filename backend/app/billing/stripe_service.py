"""Stripe Checkout (card subscriptions + Vipps annual one-shot)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import stripe
from fastapi import HTTPException, status

from app.billing.plans import PlanId
from app.config import settings
from app.models import Tenant, TenantPlan

# Vipps is in Stripe's public preview for one-time payments, and only on preview API
# versions. Sent on the Vipps checkout alone; card billing stays on the SDK's version.
VIPPS_API_VERSION = "2026-12-16.preview"
PREPAID_DAYS = 365


def stripe_configured() -> bool:
    return bool(settings.stripe_secret_key)


def _configure() -> None:
    if not settings.stripe_secret_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="stripe_unconfigured"
        )
    stripe.api_key = settings.stripe_secret_key


def _price_for(plan: PlanId, *, annual: bool) -> str:
    mapping = {
        (PlanId.team, False): settings.stripe_price_team_monthly,
        (PlanId.business, False): settings.stripe_price_business_monthly,
        (PlanId.team, True): settings.stripe_price_team_annual,
        (PlanId.business, True): settings.stripe_price_business_annual,
    }
    price = mapping.get((plan, annual), "")
    if not price:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="stripe_price_unconfigured",
        )
    return price


def ensure_customer(tenant: Tenant, *, email: str) -> str:
    _configure()
    if tenant.stripe_customer_id:
        return tenant.stripe_customer_id
    customer = stripe.Customer.create(
        email=email,
        name=tenant.name,
        metadata={"tenant_id": str(tenant.id), "domain": tenant.workspace_domain},
    )
    tenant.stripe_customer_id = customer.id
    return customer.id


def create_subscription_checkout(
    tenant: Tenant,
    *,
    plan: PlanId,
    email: str,
    success_url: str,
    cancel_url: str,
) -> str:
    if plan == PlanId.free:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid_plan")
    _configure()
    customer_id = ensure_customer(tenant, email=email)
    price = _price_for(plan, annual=False)
    session = stripe.checkout.Session.create(
        mode="subscription",
        customer=customer_id,
        success_url=success_url,
        cancel_url=cancel_url,
        line_items=[{"price": price, "quantity": 1}],
        allow_promotion_codes=True,
        metadata={
            "tenant_id": str(tenant.id),
            "plan": plan.value,
            "billing": "monthly",
        },
        subscription_data={
            "metadata": {"tenant_id": str(tenant.id), "plan": plan.value},
        },
    )
    if not session.url:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="stripe_session_failed")
    return session.url


def create_vipps_annual_checkout(
    tenant: Tenant,
    *,
    plan: PlanId,
    email: str,
    success_url: str,
    cancel_url: str,
) -> str:
    """One-year prepaid via Vipps (Stripe payment mode).

    Stripe Vipps cannot run in subscription Checkout mode, so annual is a
    one-time payment that sets plan_expires_at for 365 days. A company that still
    has a card subscription must end it first, or it would pay for both.
    """
    if plan == PlanId.free:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid_plan")
    if not settings.stripe_vipps_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="vipps_unconfigured"
        )
    if tenant.stripe_subscription_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="card_subscription_active"
        )
    _configure()
    customer_id = ensure_customer(tenant, email=email)
    price = _price_for(plan, annual=True)
    metadata = {
        "tenant_id": str(tenant.id),
        "plan": plan.value,
        "billing": "annual_vipps",
    }
    # Renewing early keeps the days already paid for.
    if tenant.plan == TenantPlan(plan.value) and tenant.plan_expires_at is not None:
        metadata["paid_until"] = str(int(tenant.plan_expires_at.timestamp()))
    session = stripe.checkout.Session.create(
        mode="payment",
        customer=customer_id,
        success_url=success_url,
        cancel_url=cancel_url,
        line_items=[{"price": price, "quantity": 1}],
        payment_method_types=["vipps", "card"],
        metadata=metadata,
        stripe_version=VIPPS_API_VERSION,
    )
    if not session.url:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="stripe_session_failed")
    return session.url


def create_billing_portal(tenant: Tenant, *, return_url: str) -> str:
    _configure()
    if not tenant.stripe_customer_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="no_stripe_customer")
    session = stripe.billing_portal.Session.create(
        customer=tenant.stripe_customer_id,
        return_url=return_url,
    )
    if not session.url:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="stripe_session_failed")
    return session.url


def prepaid_until(session: dict) -> datetime:
    """When a paid one-year checkout runs out.

    Worked out only from the checkout itself, so a webhook Stripe sends twice gives
    the same date and never adds a second year.
    """
    meta = session.get("metadata") or {}
    created = session.get("created")
    start = int(created) if created else int(datetime.now(UTC).timestamp())
    paid_until = str(meta.get("paid_until") or "")
    if paid_until.isdigit():
        start = max(start, int(paid_until))
    return datetime.fromtimestamp(start, UTC) + timedelta(days=PREPAID_DAYS)


def apply_plan(
    tenant: Tenant,
    *,
    plan: PlanId,
    subscription_id: str | None = None,
    paid_until: datetime | None = None,
) -> None:
    tenant.plan = TenantPlan(plan.value)
    if subscription_id is not None:
        tenant.stripe_subscription_id = subscription_id
        tenant.plan_expires_at = None
    if paid_until is not None:
        tenant.stripe_subscription_id = None
        tenant.plan_expires_at = paid_until


def downgrade_to_free(tenant: Tenant) -> None:
    tenant.plan = TenantPlan.free
    tenant.stripe_subscription_id = None
    tenant.plan_expires_at = None


def cancel_subscription(tenant: Tenant) -> None:
    """Stop card billing for a company that is about to be deleted.

    A subscription Stripe no longer knows, or one already cancelled, has nothing
    left to stop. Any other failure stops the deletion, so nobody keeps paying
    for a company that is gone. Vipps annual payments have no subscription.
    """
    if not tenant.stripe_subscription_id:
        return
    _configure()
    try:
        stripe.Subscription.cancel(tenant.stripe_subscription_id)
    except stripe.InvalidRequestError:
        return
    except stripe.StripeError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="billing_cancel_failed"
        ) from exc


def parse_webhook(payload: bytes, sig_header: str) -> dict[str, Any]:
    if not settings.stripe_webhook_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="stripe_unconfigured"
        )
    try:
        event = stripe.Webhook.construct_event(
            payload, sig_header, settings.stripe_webhook_secret
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="invalid_stripe_signature"
        ) from exc
    # stripe-python returns StripeObjects; convert so handlers can use .get().
    if hasattr(event, "to_dict"):
        return event.to_dict()
    return dict(event)


def tenant_id_from_metadata(meta: dict | Any | None) -> UUID | None:
    if not meta:
        return None
    if hasattr(meta, "to_dict"):
        meta = meta.to_dict()
    raw = meta.get("tenant_id") if isinstance(meta, dict) else getattr(meta, "tenant_id", None)
    if not raw:
        return None
    try:
        return UUID(str(raw))
    except ValueError:
        return None


def plan_from_subscription_items(sub: dict) -> str | None:
    """The plan whose Stripe price this subscription bills, if it is one of ours."""
    by_price = {
        price: plan.value
        for price, plan in (
            (settings.stripe_price_team_monthly, PlanId.team),
            (settings.stripe_price_team_annual, PlanId.team),
            (settings.stripe_price_business_monthly, PlanId.business),
            (settings.stripe_price_business_annual, PlanId.business),
        )
        if price
    }
    items = ((sub.get("items") or {}).get("data") or []) if isinstance(sub, dict) else []
    found = {
        by_price[price_id]
        for item in items
        if isinstance(item, dict)
        and (price_id := ((item.get("price") or {}).get("id") if isinstance(item.get("price"), dict) else None))
        in by_price
    }
    if found == {PlanId.team.value, PlanId.business.value}:
        return PlanId.business.value
    return found.pop() if found else None
