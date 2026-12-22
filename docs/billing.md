# Billing (Stripe + Vipps)

Free / Team / Business plans with seat and app limits. Card subscriptions go through
Stripe Checkout. Vipps is a one-time payment for a year, switched off until Stripe
approves it for us (see below).

## Vipps: what Stripe allows

Checked 22 December 2026 in [Stripe's Vipps docs](https://docs.stripe.com/payments/vipps):

- One-time Vipps payments opened as a **public preview** on 16 December 2026, for
  Norwegian businesses too. They need the API version `2026-12-16.preview`, which we send
  on the Vipps checkout only.
- **Subscriptions are not possible** with Vipps in Checkout. Recurring Vipps is a private
  preview you have to ask Stripe for. So a year with Vipps does not renew by itself.
- Stripe lists Vipps for **selling to consumers (B2C), not to businesses (B2B)**. Our
  customers are companies, so ask Stripe support before turning it on.

## Plans (display prices in NOK)

| Plan     | Monthly | Annual (Vipps) | Seats | Apps | Audit retention |
|----------|---------|----------------|-------|------|-----------------|
| Free     | -       | -              | 10    | 3    | 14 days         |
| Team     | 99      | 990            | 50    | 15   | 90 days         |
| Business | 249     | 2490           | 250   | 25   | 365 days        |

Owners open **Billing** in the dashboard. Without Stripe keys the UI still shows
usage and plan cards (demo mode).

## Env vars

Set on the dashboard web service (Render dashboard or `render.yaml` sync:false):

```
STRIPE_SECRET_KEY=sk_test_...
STRIPE_WEBHOOK_SECRET=whsec_...
STRIPE_PRICE_TEAM_MONTHLY=price_...
STRIPE_PRICE_BUSINESS_MONTHLY=price_...
STRIPE_PRICE_TEAM_ANNUAL=price_...
STRIPE_PRICE_BUSINESS_ANNUAL=price_...
STRIPE_VIPPS_ENABLED=false   # true only once Stripe has said yes to Vipps for this account
```

Leave secrets empty locally to exercise the Billing screen without charging.

## Stripe Dashboard setup

1. Create Products + Prices (NOK) matching Team/Business. The monthly prices are
   **recurring**. The annual prices must be **one-time**: a recurring price can't be paid
   with Vipps.
2. Ask Stripe support if this account may take Vipps for software sold to companies. If
   yes, turn on **Vipps** under Settings, Payment methods.
3. Add a webhook endpoint: `https://<your-host>/billing/webhook`
   - Events: `checkout.session.completed`, `checkout.session.async_payment_succeeded`,
     `customer.subscription.updated`, `customer.subscription.deleted`
4. Enable Customer Portal for cancel / payment method updates.

## How checkout works

- **Card monthly** → Checkout `mode=subscription`; webhook stores `stripe_subscription_id`
  and sets `tenant.plan`.
- **Vipps annual** → Checkout `mode=payment` with `payment_method_types` including `vipps`;
  webhook sets `plan_expires_at` to 365 days after the checkout (no recurring Vipps charge).
  Renewing the same plan early adds the year after the days already paid for, and a webhook
  sent twice never adds two. A company with a card subscription has to end it first, so it
  doesn't pay twice.
- Expired prepaid plans fall back to Free until renewed.
- The audit log only returns events inside the plan's retention window. Older rows stay in the database and reappear after an upgrade.

## Local webhook testing

```
stripe listen --forward-to localhost:8000/billing/webhook
```

Use the printed `whsec_…` as `STRIPE_WEBHOOK_SECRET`.

## API

- `GET /billing/plans`: public catalog
- `GET /billing/status`: current plan + usage (auth)
- `POST /billing/checkout`: owner only; body `{ plan, method }`
- `POST /billing/portal`: Stripe Customer Portal (owner)
- `POST /billing/webhook`: Stripe signed events
