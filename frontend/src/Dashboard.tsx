import { useEffect, useMemo, useRef, useState } from "react";
import {
  AuditEvent,
  Company,
  downloadAuditCsv,
  verifyAuditChain,
  type AuditChainCheck,
  ensureCompanyInvite,
  fetchCompanyLogo,
  getCompanyInvite,
  listAuditEvents,
  listCompanies,
  listUsers,
  logoutUrl,
  Me,
  rotateCompanyInvite,
  switchCompany,
  TenantUser,
} from "./api";
import AiToolsPanel from "./AiToolsPanel";
import AppsPanel from "./AppsPanel";
import AppTiles from "./AppTiles";
import AskPanel from "./AskPanel";
import AuditTable from "./AuditTable";
import Avatar from "./Avatar";
import BillingPanel from "./BillingPanel";
import BrandMark from "./BrandMark";
import {
  AppDenial,
  formatDay,
  formatTimestamp,
  isPersonalWorkspace,
  isWithinDays,
  messageForApiError,
  messageForAppDenial,
  messageForDashboardError,
  planNearLimit,
  workspaceLabel,
} from "./format";
import { useLang } from "./i18n";
import {
  IconAsk,
  IconCreditCard,
  IconGrid,
  IconList,
  IconLogout,
  IconOrg,
  IconPlay,
  IconPlug,
  IconRefresh,
  IconSearch,
  IconShield,
  IconSparkle,
  IconUsers,
} from "./Icons";
import LanguageToggle from "./LanguageToggle";
import DeleteCompanyPanel from "./DeleteCompanyPanel";
import DomainsPanel from "./DomainsPanel";
import ExportCompanyPanel from "./ExportCompanyPanel";
import OrganizationPanel from "./OrganizationPanel";
import PartnersPanel from "./PartnersPanel";
import StatCard from "./StatCard";
import WeekActivity from "./WeekActivity";
import UserTable from "./UserTable";
import WebhooksPanel from "./WebhooksPanel";
import { HELP_EMAIL, HELP_MAILTO } from "./contact";

/** Audit rows loaded for Overview: recent activity and the 7-day bars. The API allows 200. */
const AUDIT_LOAD = 200;
const AUDIT_POLL_MS = 30_000;

type View = "overview" | "ask" | "people" | "apps" | "ai-tools" | "organization" | "audit" | "billing";
type RoleFilter = "all" | "admin" | "user";

const VIEWS: View[] = ["overview", "ask", "people", "apps", "ai-tools", "organization", "audit", "billing"];

function viewFromUrl(isAdmin: boolean): View {
  const raw = new URLSearchParams(window.location.search).get("view");
  if (!raw || !VIEWS.includes(raw as View)) return "overview";
  const next = raw as View;
  if (!isAdmin && next !== "overview" && next !== "ask") return "overview";
  return next;
}

function setViewInUrl(next: View) {
  const url = new URL(window.location.href);
  if (next === "overview") url.searchParams.delete("view");
  else url.searchParams.set("view", next);
  window.history.replaceState(null, "", `${url.pathname}${url.search}`);
}

type Props = {
  me: Me;
  /** Set when the user was just refused access to an app at /oauth/authorize. */
  denial?: AppDenial | null;
  /** Other authorize errors (unknown client, bad redirect, …) while logged in. */
  entryError?: string | null;
};

export default function Dashboard({ me, denial = null, entryError = null }: Props) {
  const { lang, t } = useLang();
  const isAdmin = me.role === "admin";
  const [view, setViewState] = useState<View>(() => viewFromUrl(isAdmin));
  const [tilesKey, setTilesKey] = useState(0);
  const [showDenial, setShowDenial] = useState(Boolean(denial));
  const [users, setUsers] = useState<TenantUser[] | null>(null);
  const [events, setEvents] = useState<AuditEvent[] | null>(null);
  const [loadingUsers, setLoadingUsers] = useState(isAdmin);
  const [loadingAudit, setLoadingAudit] = useState(isAdmin);
  const [errorCode, setErrorCode] = useState<string | null>(entryError);
  const [logoUrl, setLogoUrl] = useState<string | null>(null);
  const [askConfigured, setAskConfigured] = useState(me.has_ask);
  const [query, setQuery] = useState("");
  const [roleFilter, setRoleFilter] = useState<RoleFilter>("all");

  function setView(next: View) {
    setViewState(next);
    setViewInUrl(next);
  }

  useEffect(() => {
    function onNavigate(event: Event) {
      const view = (event as CustomEvent<{ view?: string }>).detail?.view;
      if (!view || !VIEWS.includes(view as View)) return;
      const next = view as View;
      if (!isAdmin && next !== "overview" && next !== "ask") return;
      setView(next);
    }
    window.addEventListener("tenant-access:navigate", onNavigate);
    return () => window.removeEventListener("tenant-access:navigate", onNavigate);
  }, [isAdmin]);

  // Prefer the people list for ownership: /auth/me can be stale if the page
  // was opened before the owner migration and only People was refreshed.
  const actorIsOwner =
    Boolean(me.is_owner) ||
    Boolean(users?.some((u) => u.id === me.id && u.is_owner));

  async function refresh() {
    if (!isAdmin) return;
    setLoadingUsers(true);
    setLoadingAudit(true);
    setErrorCode(null);
    try {
      const [nextUsers, nextEvents] = await Promise.all([listUsers(), listAuditEvents(AUDIT_LOAD)]);
      setUsers(nextUsers);
      setEvents(nextEvents);
    } catch (err) {
      setErrorCode(err instanceof Error && err.message ? err.message : "load_people");
      setUsers((current) => current ?? []);
      setEvents((current) => current ?? []);
    } finally {
      setLoadingUsers(false);
      setLoadingAudit(false);
    }
  }

  useEffect(() => {
    void refresh();
  }, []);

  // The audit log is not pushed live: reload it quietly every 30 seconds while the
  // Audit page is open and the browser tab is visible, and when the tab comes back.
  function reloadAudit() {
    if (!isAdmin) return;
    void listAuditEvents(AUDIT_LOAD).then(setEvents).catch(() => undefined);
  }
  useEffect(() => {
    if (view !== "audit" || !isAdmin) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") reloadAudit();
    }, AUDIT_POLL_MS);
    const onVisible = () => {
      if (document.visibilityState === "visible") reloadAudit();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [view, isAdmin]);

  // Partner mode: companies this sign-in belongs to. One means no switcher.
  const [companies, setCompanies] = useState<Company[]>([]);
  const [switchError, setSwitchError] = useState(false);
  useEffect(() => {
    if (me.demo) return;
    void listCompanies()
      .then(setCompanies)
      .catch(() => setCompanies([]));
  }, [me.demo]);

  async function onSwitchCompany(tenantId: string) {
    if (tenantId === me.tenant_id) return;
    setSwitchError(false);
    try {
      await switchCompany(tenantId);
      // A fresh document, so every panel loads for the new company.
      window.location.assign(`/?_=${Date.now()}`);
    } catch {
      setSwitchError(true);
    }
  }

  // On a phone the nav is one sideways-scrolling row; keep the current page's item in it.
  const navRef = useRef<HTMLElement>(null);
  useEffect(() => {
    const nav = navRef.current;
    const active = nav?.querySelector<HTMLElement>(".nav-item.active");
    if (!nav || !active || nav.scrollWidth <= nav.clientWidth) return;
    const left = active.offsetLeft - nav.offsetLeft;
    const right = left + active.offsetWidth;
    if (left < nav.scrollLeft || right > nav.scrollLeft + nav.clientWidth) {
      nav.scrollLeft = left - 16;
    }
  }, [view]);

  useEffect(() => {
    if (!me.has_logo) {
      setLogoUrl(null);
      return;
    }
    let objectUrl: string | null = null;
    let cancelled = false;
    fetchCompanyLogo().then((url) => {
      if (cancelled) {
        if (url) URL.revokeObjectURL(url);
        return;
      }
      objectUrl = url;
      setLogoUrl(url);
    });
    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [me.has_logo]);

  const stats = useMemo(() => {
    const list = users ?? [];
    return {
      total: list.length,
      // Outside admins (partner mode) don't use the plan's seats.
      seats: list.filter((u) => !u.external).length,
      admins: list.filter((u) => u.role === "admin").length,
      members: list.filter((u) => u.role === "user").length,
      activeWeek: list.filter((u) => isWithinDays(u.last_login_at, 7)).length,
    };
  }, [users]);

  const recentEvents = useMemo(() => (events ?? []).slice(0, 5), [events]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return (users ?? []).filter((u) => {
      if (roleFilter !== "all" && u.role !== roleFilter) return false;
      if (!needle) return true;
      return (
        u.email.toLowerCase().includes(needle) ||
        (u.display_name ?? "").toLowerCase().includes(needle)
      );
    });
  }, [users, query, roleFilter]);

  const pendingPeople = loadingUsers && !users;
  const pendingAudit = loadingAudit && !events;
  const isFiltering = query.trim() !== "" || roleFilter !== "all";
  const loading = loadingUsers || loadingAudit;

  const title =
    view === "overview"
      ? t("nav.overview")
      : view === "ask"
        ? t("nav.ask")
        : view === "people"
          ? t("nav.people")
          : view === "apps"
            ? t("nav.apps")
            : view === "ai-tools"
              ? t("nav.aiTools")
              : view === "organization"
                ? t("nav.organization")
                : view === "billing"
                  ? t("nav.billing")
                  : t("nav.audit");

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">
          <BrandMark size={28} />
          <span className="brand-name">{t("brand")}</span>
        </div>

        <div className={companies.length > 1 ? "tenant-chip has-switch" : "tenant-chip"}>
          <span className="tenant-chip-label">{t("sidebar.tenant")}</span>
          <div className="tenant-brand">
            {logoUrl ? (
              <img className="tenant-logo" src={logoUrl} alt="" width={28} height={28} />
            ) : null}
            <div>
              <strong>{me.tenant_name}</strong>
              <span className="tenant-chip-domain">{workspaceLabel(me.workspace_domain)}</span>
            </div>
          </div>
          {companies.length > 1 ? (
            <label className="company-switch">
              <span className="sr-only">{t("switch.label")}</span>
              <select
                value={me.tenant_id}
                onChange={(event) => void onSwitchCompany(event.target.value)}
              >
                {companies.map((company) => (
                  <option key={company.tenant_id} value={company.tenant_id}>
                    {company.name}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          {switchError ? (
            <p className="company-switch-error" role="alert">
              {t("switch.failed")}
            </p>
          ) : null}
        </div>

        <nav className="nav" ref={navRef} aria-label={t("nav.label")}>
          <button
            type="button"
            className={view === "overview" ? "nav-item active" : "nav-item"}
            onClick={() => setView("overview")}
          >
            <IconGrid />
            {t("nav.overview")}
          </button>
          <button
            type="button"
            className={view === "ask" ? "nav-item active" : "nav-item"}
            onClick={() => setView("ask")}
          >
            <IconAsk />
            {t("nav.ask")}
          </button>
          {isAdmin ? (
            <>
              <button
                type="button"
                className={view === "people" ? "nav-item active" : "nav-item"}
                onClick={() => setView("people")}
              >
                <IconUsers />
                {t("nav.people")}
                {users ? <span className="nav-count">{users.length}</span> : null}
              </button>
              <button
                type="button"
                className={view === "apps" ? "nav-item active" : "nav-item"}
                onClick={() => setView("apps")}
              >
                <IconPlug />
                {t("nav.apps")}
              </button>
              <button
                type="button"
                className={view === "ai-tools" ? "nav-item active" : "nav-item"}
                onClick={() => setView("ai-tools")}
              >
                <IconSparkle />
                {t("nav.aiTools")}
              </button>
              <button
                type="button"
                className={view === "organization" ? "nav-item active" : "nav-item"}
                onClick={() => setView("organization")}
              >
                <IconOrg />
                {t("nav.organization")}
              </button>
              <button
                type="button"
                className={view === "audit" ? "nav-item active" : "nav-item"}
                onClick={() => setView("audit")}
              >
                <IconList />
                {t("nav.audit")}
                {events ? <span className="nav-count">{events.length}</span> : null}
              </button>
              <button
                type="button"
                className={view === "billing" ? "nav-item active" : "nav-item"}
                onClick={() => setView("billing")}
              >
                <IconCreditCard />
                {t("nav.billing")}
              </button>
            </>
          ) : null}
        </nav>

        <div className="sidebar-foot">
          <div className="me">
            <Avatar name={me.display_name} email={me.email} />
            <div className="me-text">
              <span className="me-name">{me.display_name || me.email}</span>
              <span className="me-role">
                {actorIsOwner ? (
                  <IconShield width={12} height={12} className="me-role-icon" />
                ) : null}
                {actorIsOwner
                  ? t("role.ownerLabel")
                  : isAdmin
                    ? t("role.admin")
                    : t("role.member")}
              </span>
            </div>
          </div>
          <a className="sidebar-help" href={HELP_MAILTO}>
            <span>{t("sidebar.help")}</span>
            <span className="sidebar-help-email">{HELP_EMAIL}</span>
          </a>
          <div className="sidebar-actions">
            <LanguageToggle variant="dark" />
            <a className="btn btn-ghost" href={logoutUrl()}>
              <IconLogout />
              {t("signout")}
            </a>
          </div>
        </div>
      </aside>

      <main className="content">
        <header className="content-head">
          <div>
            <p className="crumb">{me.tenant_name}</p>
            <h1>{title}</h1>
          </div>
          {isAdmin ? (
            <div className="head-actions">
              {view === "people" ? (
                <label className="search">
                  <IconSearch />
                  <input
                    type="search"
                    placeholder={t("search.placeholder")}
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                  />
                </label>
              ) : null}
              <button
                type="button"
                className="btn btn-ghost"
                onClick={() => void refresh()}
                disabled={loading}
                title={t("refresh")}
              >
                <IconRefresh className={loading ? "spin" : undefined} />
                <span className="sr-only">{t("refresh")}</span>
              </button>
            </div>
          ) : null}
        </header>

        {me.demo ? (
          <div className="banner info demo-banner" role="status">
            <IconPlay width={16} height={16} />
            <div>
              <strong>
                {t("demo.banner", {
                  name: me.display_name || me.email,
                  tenant: me.tenant_name,
                })}
              </strong>
              <p className="banner-sub">{t("demo.bannerHint")}</p>
            </div>
            <a className="btn btn-ghost btn-sm" href={logoutUrl()}>
              {t("demo.leave")}
            </a>
          </div>
        ) : null}
        {errorCode ? (
          <p className="banner error" role="alert">
            {messageForDashboardError(errorCode, lang)}
          </p>
        ) : null}
        {showDenial && denial ? (
          <p className="banner error banner-dismiss" role="alert">
            <span>{messageForAppDenial(denial, lang)}</span>
            <button type="button" className="link" onClick={() => setShowDenial(false)}>
              {t("apps.done")}
            </button>
          </p>
        ) : null}

        {view === "ask" ? (
          <AskPanel
            isAdmin={isAdmin}
            tenantName={me.tenant_name}
            initialConfigured={askConfigured}
            onConfiguredChange={setAskConfigured}
          />
        ) : view === "ai-tools" && isAdmin ? (
          <AiToolsPanel />
        ) : view === "organization" ? (
          <>
            <OrganizationPanel
              isOwner={actorIsOwner}
              name={me.tenant_name}
              domain={me.workspace_domain}
              logoUrl={logoUrl}
              onLogo={(url) => {
                setLogoUrl((current) => {
                  if (current && current !== url) URL.revokeObjectURL(current);
                  return url;
                });
              }}
            />
            {isAdmin ? (
              <>
                <DomainsPanel isOwner={actorIsOwner} tenantName={me.tenant_name} />
                <WebhooksPanel />
              </>
            ) : null}
            {actorIsOwner && !me.demo ? (
              <>
                <ExportCompanyPanel />
                <DeleteCompanyPanel name={me.tenant_name} domain={me.workspace_domain} />
              </>
            ) : null}
          </>
        ) : !isAdmin ? (
          <>
            <AppTiles refreshKey={tilesKey} signedInEmail={me.email} />
            <section className="panel">
              <div className="panel-head">
                <h2>{t("member.title")}</h2>
              </div>
              <div className="member-view">
                <Avatar name={me.display_name} email={me.email} size="lg" />
                <div>
                  <strong>{me.display_name || me.email}</strong>
                  <p className="hint">{me.email}</p>
                  <p className="hint">
                    {t("member.body", {
                      tenant: me.tenant_name,
                      time: formatTimestamp(me.last_login_at, lang),
                    })}
                  </p>
                </div>
              </div>
            </section>
          </>
        ) : view === "overview" ? (
          <>
            <section className="stats">
              <StatCard
                label={t("stats.people")}
                value={pendingPeople ? "-" : stats.total}
                hint={t("stats.peopleHint")}
              />
              <StatCard label={t("stats.admins")} value={pendingPeople ? "-" : stats.admins} />
              <StatCard label={t("stats.members")} value={pendingPeople ? "-" : stats.members} />
              <StatCard
                label={t("stats.active")}
                value={pendingPeople ? "-" : stats.activeWeek}
              >
                {events ? <WeekActivity events={events} complete={events.length < AUDIT_LOAD} /> : null}
              </StatCard>
            </section>

            <AppTiles refreshKey={tilesKey} signedInEmail={me.email} />

            <section className="panel">
              <div className="panel-head">
                <div>
                  <h2>{t("recent.title")}</h2>
                  <p className="hint">{t("recent.hint", { domain: workspaceLabel(me.workspace_domain) })}</p>
                </div>
                <button type="button" className="link" onClick={() => setView("audit")}>
                  {t("recent.viewAll")}
                </button>
              </div>
              {pendingAudit ? (
                <TableSkeleton rows={3} />
              ) : (
                <AuditTable
                  events={recentEvents}
                  compact
                  emptyTitle={t("recent.emptyTitle")}
                  emptyBody={t("recent.emptyBody")}
                />
              )}
            </section>
          </>
        ) : view === "people" ? (
          <>
          <section className="card">
            <div className="card-head">
              <div>
                <h2>{t("people.title", { tenant: me.tenant_name })}</h2>
                <p className="hint">
                  {t("people.count", { shown: filtered.length, total: stats.total })}
                </p>
                <p className="hint">
                  {t("people.usage", { used: stats.seats, max: me.max_users })}
                  {planNearLimit(stats.seats, me.max_users) ? (
                    <>
                      {" · "}
                      <button type="button" className="link" onClick={() => setView("billing")}>
                        {t("plan.upgrade")}
                      </button>
                    </>
                  ) : null}
                </p>
              </div>
              <div className="people-toolbar">
                {isAdmin && !isPersonalWorkspace(me.workspace_domain) ? (
                  <InviteLinkControls domain={me.workspace_domain} />
                ) : null}
                <div className="segmented" role="group" aria-label={t("filter.label")}>
                  {(
                    [
                      ["all", t("filter.all")],
                      ["admin", t("filter.admins")],
                      ["user", t("filter.members")],
                    ] as [RoleFilter, string][]
                  ).map(([value, label]) => (
                    <button
                      key={value}
                      type="button"
                      className={roleFilter === value ? "seg active" : "seg"}
                      onClick={() => setRoleFilter(value)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>
            </div>
            {pendingPeople ? (
              <TableSkeleton rows={5} />
            ) : (
              <UserTable
                users={filtered}
                currentUserId={me.id}
                actorIsOwner={actorIsOwner}
                canManage={isAdmin}
                onUserUpdated={(updated) => {
                  setUsers((current) =>
                    (current ?? []).map((u) => (u.id === updated.id ? updated : u)),
                  );
                  void listAuditEvents(AUDIT_LOAD).then(setEvents).catch(() => undefined);
                }}
                onUserDeleted={(userId) => {
                  setUsers((current) => (current ?? []).filter((u) => u.id !== userId));
                  void listAuditEvents(AUDIT_LOAD).then(setEvents).catch(() => undefined);
                }}
                emptyTitle={isFiltering ? t("people.noMatches") : t("people.emptyTitle")}
                emptyBody={isFiltering ? t("people.noMatchesBody") : t("people.emptyBody")}
              />
            )}
          </section>
          {actorIsOwner ? (
            <PartnersPanel
              tenantName={me.tenant_name}
              onChange={() => void listAuditEvents(AUDIT_LOAD).then(setEvents).catch(() => undefined)}
            />
          ) : null}
          </>
        ) : view === "apps" ? (
          <AppsPanel
            tenantName={me.tenant_name}
            workspaceDomain={me.workspace_domain}
            users={users}
            maxApps={me.max_apps}
            onUpgrade={() => setView("billing")}
            onChanged={() => {
              setTilesKey((k) => k + 1);
              void listAuditEvents(AUDIT_LOAD).then(setEvents).catch(() => undefined);
            }}
          />
        ) : view === "billing" ? (
          <BillingPanel isOwner={actorIsOwner} />
        ) : (
          <section className="card">
            <div className="card-head">
              <div>
                <h2>{t("audit.title")}</h2>
                <p className="hint">
                  {t("audit.hint", {
                    count: events?.length ?? 0,
                    days: me.audit_retention_days ?? 14,
                  })}
                </p>
              </div>
              <AuditExportButton onCheck={reloadAudit} />
            </div>
            {pendingAudit ? (
              <TableSkeleton rows={5} />
            ) : (
              <AuditTable
                events={events ?? []}
                emptyTitle={t("audit.emptyTitle")}
                emptyBody={t("audit.emptyBody")}
              />
            )}
          </section>
        )}
      </main>
    </div>
  );
}

function InviteLinkControls({ domain }: { domain: string }) {
  const { lang, t } = useLang();
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const [expiresAt, setExpiresAt] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    getCompanyInvite()
      .then((invite) => {
        if (!cancelled) setExpiresAt(invite?.expires_at ?? null);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(false), 2000);
    return () => window.clearTimeout(timer);
  }, [copied]);

  async function copyInvite() {
    setBusy(true);
    setError(null);
    try {
      const invite = await ensureCompanyInvite();
      setExpiresAt(invite.expires_at);
      // Prefer current SPA origin so the link always lands on this dashboard.
      const url = `${window.location.origin}/?invite=${invite.token}`;
      await navigator.clipboard.writeText(url);
      setCopied(true);
    } catch (err) {
      setError(messageForApiError(err instanceof Error ? err.message : "generic", lang));
    } finally {
      setBusy(false);
    }
  }

  async function rotate() {
    if (!window.confirm(t("people.inviteRotateConfirm"))) return;
    setBusy(true);
    setError(null);
    try {
      const invite = await rotateCompanyInvite();
      setExpiresAt(invite.expires_at);
      const url = `${window.location.origin}/?invite=${invite.token}`;
      await navigator.clipboard.writeText(url);
      setCopied(true);
    } catch (err) {
      setError(messageForApiError(err instanceof Error ? err.message : "generic", lang));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="invite-controls">
      <button
        type="button"
        className="btn btn-primary"
        onClick={() => void copyInvite()}
        disabled={busy}
      >
        {busy ? t("people.inviteWorking") : copied ? t("people.inviteCopied") : t("people.invite")}
      </button>
      <button
        type="button"
        className="btn btn-ghost"
        onClick={() => void rotate()}
        disabled={busy}
      >
        {t("people.inviteRotate")}
      </button>
      <p className="hint invite-hint">
        {t("people.inviteHint", { domain })}
        {expiresAt ? ` ${t("people.inviteExpires", { date: formatDay(expiresAt, lang) })}` : null}
      </p>
      {error ? (
        <p className="banner error" role="alert">
          {error}
        </p>
      ) : null}
    </div>
  );
}

function AuditExportButton({ onCheck }: { onCheck: () => void }) {
  const { lang, t } = useLang();
  const [busy, setBusy] = useState(false);
  const [checking, setChecking] = useState(false);
  const [check, setCheck] = useState<AuditChainCheck | null>(null);
  const [error, setError] = useState<string | null>(null);
  const count = (value: number) => value.toLocaleString(lang === "no" ? "nb-NO" : "en-GB");
  return (
    <div className="card-head-actions">
      <div className="audit-actions">
        <button
          type="button"
          className="btn btn-ghost"
          disabled={checking}
          onClick={() => {
            setChecking(true);
            setError(null);
            onCheck();
            void verifyAuditChain()
              .then(setCheck)
              .catch((err) => setError(err instanceof Error ? err.message : "error"))
              .finally(() => setChecking(false));
          }}
        >
          {checking ? t("audit.checking") : t("audit.check")}
        </button>
        <button
          type="button"
          className="btn btn-ghost"
          disabled={busy}
          onClick={() => {
            setBusy(true);
            setError(null);
            void downloadAuditCsv()
              .catch((err) => setError(err instanceof Error ? err.message : "error"))
              .finally(() => setBusy(false));
          }}
        >
          {busy ? t("audit.exporting") : t("audit.export")}
        </button>
      </div>
      {check ? (
        <p className={check.ok ? "hint audit-check" : "hint audit-check error-text"} role="status">
          {check.demo
            ? t("audit.checkDemo")
            : check.ok
              ? t("audit.checkOk", { count: count(check.checked) })
              : t(check.problem === "missing" ? "audit.checkMissing" : "audit.checkChanged", {
                  seq: String(check.broken_at ?? "-"),
                })}
          {check.ok && check.head_hash ? (
            <>
              {" "}
              {t("audit.checkHead", { seq: String(check.head_seq) })}{" "}
              <code className="mono" title={check.head_hash}>
                {check.head_hash.slice(0, 16)}
              </code>
            </>
          ) : null}
          {check.pruned_through ? (
            <> {t("audit.checkPruned", { seq: String(check.pruned_through) })}</>
          ) : null}
          {check.unsealed ? <> {t("audit.checkUnsealed", { count: count(check.unsealed) })}</> : null}
        </p>
      ) : null}
      {error ? (
        <p className="hint error-text" role="alert">
          {messageForApiError(error, lang)}
        </p>
      ) : null}
    </div>
  );
}

function TableSkeleton({ rows }: { rows: number }) {
  return (
    <div className="skeleton-table" aria-busy="true">
      {Array.from({ length: rows }).map((_, index) => (
        <div className="skeleton-row" key={index}>
          <span className="sk sk-avatar" />
          <span className="sk sk-line w-40" />
          <span className="sk sk-line w-15" />
          <span className="sk sk-line w-20" />
        </div>
      ))}
    </div>
  );
}
