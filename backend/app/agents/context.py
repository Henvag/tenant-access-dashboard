"""Workspace briefing for Ask.

Built per request for the person asking, only from rows they could already see.
When a question is provided, heavy sections (people, audit, …) are included only
if the question needs them, to save free-tier tokens and latency.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.plans import PLANS, effective_plan_id, limits_for_tenant, retention_cutoff
from app.domain import is_personal_workspace
from app.models import AccessPolicy, AiToolToken, AppGrant, AuditEvent, OAuthClient, User, UserRole

PEOPLE_LIMIT = 60
EVENTS_LIMIT = 25

PRODUCT_PRIMER = """\
About Tenant Access (the product this workspace runs on):
- People sign in with their Google or Microsoft work account. There are no separate passwords. \
The email domain decides which company workspace they land in.
- Roles: the first person on a domain becomes the owner. The owner can promote members to \
admin and demote them. Admins can see People, Apps, Organization, Audit, and Billing, and can \
disable or enable people. Only the owner can promote, demote, change the logo, or manage billing.
- Disabling a person blocks their next sign-in immediately. Apps that registered a logout URL \
are told to end their session; other apps keep their own session until it expires.
- Apps: company tools that support OpenID Connect (Grafana, Outline, and others) are registered \
under Apps. Tenant Access is their identity provider. Each app has an access policy: everyone, \
admins only, or assigned people. People open their apps from the Overview tab.
- Invite link: admins copy it from People. It works for 30 days, then copying makes a new one. Anyone with the link signs in with a matching work \
email and joins the workspace.
- Ask: the built-in assistant that answers questions about this workspace. It works with no \
setup. Each plan has a number of questions per day (Free 20, Team 100, Business 300). An admin \
can add the company's own paid Gemini key under Ask to remove the limit. The owner can turn Ask off.
- AI tools (admins): an admin can connect Claude, Codex, or another AI tool that supports MCP to the \
workspace with an access token. The tool can list people and apps and read the audit log, and \
with a read and write token it can also deactivate a person. Every action is in the audit log. \
Tokens are made and revoked under AI tools, expire after a set time, and stop working when their \
owner is deactivated or stops being an admin.
- Plans: Free, Team, and Business differ in how many people and apps a workspace can have and \
how long the audit log is kept. Billing is under the Billing tab (owner only).
"""

SHORT_PRIMER = """\
Tenant Access in brief: people sign in with Google or Microsoft on the company domain. \
Admins manage people and apps. Apps use this dashboard as their OpenID Connect login. \
Ask is the built-in workspace helper. Admins can connect AI tools such as Claude or Codex under AI tools. \
Billing is owner-only under the Billing tab.
"""

# Keyword groups decide which optional sections to attach.
_TOPIC_WORDS: dict[str, tuple[str, ...]] = {
    "product": (
        "how do",
        "how to",
        "invite",
        "disable",
        "promote",
        "demote",
        "password",
        "sign in",
        "sign-in",
        "login",
        "what is tenant",
        "tenant access",
        "oidc",
        "openid",
        # Norwegian
        "hvordan",
        "invitere",
        "inviter",
        "slå av",
        "slår av",
        "slutter",
        "deaktiver",
        "passord",
        "logge inn",
        "innlogging",
        "legge til",
        "legger til",
    ),
    "people": (
        "people",
        "person",
        "member",
        "admin",
        "owner",
        "who is",
        "who's",
        "invite",
        "disable",
        "promote",
        "demote",
        "seat",
        "user",
        "email",
        "who ",
        "signed in",
        "logged in",
        "last sign",
        "inactive",
        # Norwegian
        "personer",
        "person",
        "ansatt",
        "medlem",
        "administrator",
        "eier",
        "hvem",
        "bruker",
        "e-post",
        "slutter",
        "logget inn",
    ),
    "apps": (
        "app",
        "apps",
        "grafana",
        "outline",
        "oidc",
        "openid",
        "redirect",
        "client",
        "access policy",
        "assigned",
        "open",
        "tool",
        # Norwegian
        "apper",
        "verktøy",
        "åpne",
        "tilgang",
    ),
    "ai_tools": (
        "ai tool",
        "agent",
        "claude",
        "codex",
        "chatgpt",
        "mcp",
        "token",
        # Norwegian
        "ki-verktøy",
        "ai-verktøy",
        "agenter",
        "nøkkel",
    ),
    "activity": (
        "audit",
        "activity",
        "recent",
        "history",
        "signed in",
        "last login",
        "this week",
        "failed",
        "event",
        # Norwegian
        "revisjon",
        "aktivitet",
        "nylig",
        "skjedd",
        "logget inn",
        "innlogging",
        "mislykke",
        "feilet",
        "siste uke",
        "denne uken",
        "hendelse",
    ),
    "billing": (
        "plan",
        "billing",
        "upgrade",
        "price",
        "paid",
        "free",
        "team",
        "business",
        "limit",
        "quota",
        "vipps",
        "stripe",
        "seat",
        # Norwegian
        "fakturering",
        "oppgrader",
        "pris",
        "betal",
        "gratis",
        "grense",
        "kvote",
    ),
    "org": ("logo", "brand", "organization", "organisation", "branding", "organisasjon"),
}


def topics_for(question: str, *, is_admin: bool) -> set[str]:
    """Which briefing sections the question needs. Empty question = full set for the role."""
    q = question.lower().strip()
    if not q:
        base = {"product", "apps", "billing"}
        if is_admin:
            base.update({"people", "ai_tools", "activity", "org"})
        return base

    found = {topic for topic, words in _TOPIC_WORDS.items() if any(word in q for word in words)}
    # Always keep a light product primer and the asker's apps.
    found.add("apps")
    if "product" not in found and not found.intersection({"people", "billing", "org", "ai_tools", "activity"}):
        found.add("product")
    return found


# Customers are Norwegian firms, so Ask talks in Norwegian time (CET in winter,
# CEST in summer). The model is told the zone so it can say so.
LOCAL_TZ = ZoneInfo("Europe/Oslo")


def _when(value: datetime | None) -> str:
    if value is None:
        return "never"
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(LOCAL_TZ).strftime("%Y-%m-%d %H:%M %Z")


def _now_line(now: datetime) -> str:
    local = now.astimezone(LOCAL_TZ)
    monday = (local - timedelta(days=local.weekday())).date()
    return (
        f"Now: {_when(now)}. This week started Monday {monday.isoformat()}; a sign-in on or after "
        "that date counts as this week. All times below are Norwegian time (Europe/Oslo)."
    )


def _deep_link_guide(*, is_admin: bool) -> str:
    lines = [
        "When you point the person to a place in the product, use a Markdown link with the view query. "
        "Use the English names below when the person writes English. Only when the person writes "
        "Norwegian, use these names instead: Oversikt, Spør, Personer, Apper, KI-verktøy, Organisasjon, "
        "Revisjonslogg, Fakturering (for example [Revisjonslogg](?view=audit)).",
        "- [Overview](?view=overview)",
        "- [Ask](?view=ask)",
    ]
    if is_admin:
        lines.extend(
            [
                "- [People](?view=people)",
                "- [Apps](?view=apps)",
                "- [AI tools](?view=ai-tools)",
                "- [Organization](?view=organization)",
                "- [Audit](?view=audit)",
                "- [Billing](?view=billing)",
            ]
        )
    else:
        lines.append(
            "Members cannot open People, Apps, AI tools, Organization, Audit, or Billing. "
            "If they need those, say an admin must help."
        )
    return "\n".join(lines)


async def workspace_briefing(
    db: AsyncSession,
    user: User,
    question: str | None = None,
) -> str:
    tenant = user.tenant
    plan = effective_plan_id(tenant).value
    limits = limits_for_tenant(tenant)
    is_admin = user.role == UserRole.admin
    is_owner = tenant.owner_user_id is not None and tenant.owner_user_id == user.id
    topics = topics_for(question or "", is_admin=is_admin)

    people_count = (
        await db.scalar(
            select(func.count()).select_from(User).where(User.tenant_id == tenant.id)
        )
        or 0
    )
    app_count = (
        await db.scalar(
            select(func.count())
            .select_from(OAuthClient)
            .where(OAuthClient.tenant_id == tenant.id)
        )
        or 0
    )

    lines: list[str] = [
        PRODUCT_PRIMER if "product" in topics else SHORT_PRIMER,
        "",
        _now_line(datetime.now(UTC)),
        "",
        "This workspace:",
        (
            f"- Workspace: {tenant.name} (private workspace for {tenant.workspace_domain})"
            if is_personal_workspace(tenant.workspace_domain)
            else f"- Company: {tenant.name} (sign-in domain @{tenant.workspace_domain})"
        ),
        f"- Plan: {plan}. Limits: {limits.max_users} people, {limits.max_apps} apps, "
        f"audit log kept {limits.audit_retention_days} days.",
        f"- Usage: {people_count} people, {app_count} apps.",
    ]
    if "billing" in topics:
        headroom_people = max(limits.max_users - people_count, 0)
        headroom_apps = max(limits.max_apps - app_count, 0)
        lines.append(
            f"- Headroom: {headroom_people} people seats left, {headroom_apps} app slots left. "
            "Owner manages plan under Billing."
        )
        lines.append(
            "- All plans: "
            + "; ".join(
                f"{plan_limits.id.value}: {plan_limits.max_users} people, "
                f"{plan_limits.max_apps} apps, audit log {plan_limits.audit_retention_days} days, "
                f"{plan_limits.ask_daily_questions} Ask questions a day"
                for plan_limits in PLANS.values()
            )
            + "."
        )

    lines.extend(
        [
            "",
            "The person asking:",
            f"- {user.display_name or user.email} ({user.email}), role "
            f"{'owner' if is_owner else user.role.value}, last sign-in {_when(user.last_login_at)}.",
            "",
            "Apps they can open:",
        ]
    )
    lines.extend(await _my_apps(db, user))

    if is_admin and "people" in topics:
        lines.append("")
        lines.append(f"People (up to {PEOPLE_LIMIT}):")
        lines.extend(await _people(db, tenant.id, tenant.owner_user_id))
    if is_admin and "apps" in topics:
        lines.append("")
        lines.append("All apps:")
        lines.extend(await _all_apps(db, tenant.id))
    if is_admin and "ai_tools" in topics:
        lines.append("")
        lines.append("Connected AI tools (access tokens):")
        lines.extend(await _ai_tools(db, tenant.id))
    if is_admin and "activity" in topics:
        lines.append("")
        lines.append(f"Recent activity (up to {EVENTS_LIMIT}, within the plan's retention):")
        lines.extend(await _events(db, tenant))
    if "org" in topics:
        lines.append("")
        lines.append(
            "Organization: the company logo is managed under Organization. Only the owner can change it."
        )

    lines.append("")
    lines.append(_deep_link_guide(is_admin=is_admin))
    lines.append("")
    lines.append(
        "Answer from this briefing. If something is not in it, say so and link to the tab "
        "where the person can look. Do not invent people, apps, or events."
    )
    return "\n".join(lines)


async def _my_apps(db: AsyncSession, user: User) -> list[str]:
    granted = set(
        (await db.scalars(select(AppGrant.client_pk).where(AppGrant.user_id == user.id))).all()
    )
    clients = (
        await db.scalars(
            select(OAuthClient)
            .where(OAuthClient.tenant_id == user.tenant_id, OAuthClient.disabled_at.is_(None))
            .order_by(OAuthClient.name)
        )
    ).all()
    out: list[str] = []
    for client in clients:
        allowed = (
            client.access_policy == AccessPolicy.everyone
            or (client.access_policy == AccessPolicy.admins and user.role == UserRole.admin)
            or (client.access_policy == AccessPolicy.assigned and client.id in granted)
        )
        if allowed:
            launch = f" ({client.launch_url})" if client.launch_url else ""
            out.append(f"- {client.name}{launch}")
    return out or ["- none yet"]


async def _people(db: AsyncSession, tenant_id, owner_id) -> list[str]:
    rows = (
        await db.scalars(
            select(User)
            .where(User.tenant_id == tenant_id)
            .order_by(User.email)
            .limit(PEOPLE_LIMIT)
        )
    ).all()
    out: list[str] = []
    for row in rows:
        role = "owner" if owner_id is not None and row.id == owner_id else row.role.value
        state = "disabled" if row.disabled_at is not None else "active"
        name = row.display_name or row.email
        out.append(f"- {name} <{row.email}>, {role}, {state}, last sign-in {_when(row.last_login_at)}")
    return out or ["- none"]


async def _all_apps(db: AsyncSession, tenant_id) -> list[str]:
    clients = (
        await db.scalars(
            select(OAuthClient)
            .where(OAuthClient.tenant_id == tenant_id)
            .order_by(OAuthClient.name)
        )
    ).all()
    out: list[str] = []
    for client in clients:
        state = "disabled" if client.disabled_at is not None else "enabled"
        logout = ", has logout URL" if client.backchannel_logout_uri else ""
        out.append(f"- {client.name}: policy {client.access_policy.value}, {state}{logout}")
    return out or ["- none yet"]


async def _ai_tools(db: AsyncSession, tenant_id) -> list[str]:
    rows = (
        await db.scalars(
            select(AiToolToken)
            .where(AiToolToken.tenant_id == tenant_id, AiToolToken.revoked_at.is_(None))
            .order_by(AiToolToken.created_at)
        )
    ).all()
    out: list[str] = []
    for row in rows:
        access = "read and write" if row.can_write else "read only"
        out.append(
            f"- {row.name}: {access}, expires {_when(row.expires_at)}, last used {_when(row.last_used_at)}"
        )
    return out or ["- none"]


async def _events(db: AsyncSession, tenant) -> list[str]:
    cutoff = retention_cutoff(tenant)
    rows = (
        await db.scalars(
            select(AuditEvent)
            .where(AuditEvent.tenant_id == tenant.id, AuditEvent.created_at >= cutoff)
            .order_by(AuditEvent.created_at.desc())
            .limit(EVENTS_LIMIT)
        )
    ).all()
    out: list[str] = []
    for row in rows:
        extra = f" ({row.error_code})" if row.error_code else ""
        out.append(f"- {_when(row.created_at)}: {row.event_type.value}{extra}, {row.email}")
    return out or ["- nothing yet"]
