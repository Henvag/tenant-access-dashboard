import { Fragment, useState } from "react";
import { AuditEvent, OffboardApp } from "./api";
import Avatar from "./Avatar";
import { formatTimestamp, relativeTime } from "./format";
import { TKey, useLang } from "./i18n";
import { IconChevron, IconGoogle, IconMicrosoft } from "./Icons";
import Tip from "./Tooltip";

type Props = {
  events: AuditEvent[];
  emptyTitle: string;
  emptyBody: string;
  compact?: boolean;
};

/** Long, human sentence for the expanded panel. */
const ERROR_KEYS: Record<string, TKey> = {
  no_tenant: "auth.no_tenant",
  invalid_domain: "auth.invalid_domain",
  domain_mismatch: "auth.domain_mismatch",
  missing_claims: "auth.missing_claims",
  unverified_email: "auth.unverified_email",
  identity_conflict: "auth.identity_conflict",
  user_disabled: "auth.user_disabled",
  oidc_failed: "auth.oidc_failed",
  managed_account_required: "auth.managed_account_required",
};

/** Two-word chip for the table row. */
const REASON_KEYS: Record<string, TKey> = {
  no_tenant: "reason.no_tenant",
  invalid_domain: "reason.invalid_domain",
  domain_mismatch: "reason.domain_mismatch",
  missing_claims: "reason.missing_claims",
  unverified_email: "reason.unverified_email",
  identity_conflict: "reason.identity_conflict",
  user_disabled: "reason.user_disabled",
  oidc_failed: "reason.oidc_failed",
  managed_account_required: "reason.managed_account_required",
};

type Tone = "neutral" | "accent" | "ok" | "warn" | "danger";

const TONE_CLASS: Record<Tone, string> = {
  neutral: "pill",
  accent: "pill pill-accent",
  ok: "pill pill-ok",
  warn: "pill pill-warn",
  danger: "pill pill-danger",
};

type Presentation = {
  labelKey: TKey;
  tone: Tone;
  /** Short chip shown in the Reason column; null renders a muted dash. */
  reason: { text: string; tone: Tone } | null;
  /** Full sentence shown in the expanded panel. */
  sentence: string;
  warn: boolean;
};

const DENIAL_REASON_KEYS: Record<string, TKey> = {
  not_assigned: "reason.not_assigned",
  app_not_set_up: "reason.app_not_set_up",
  admins_only: "reason.admins_only",
  wrong_tenant: "reason.wrong_tenant",
  app_disabled: "reason.app_disabled",
  user_disabled: "reason.user_disabled",
};

/** "Disabled by anna@x. Signed out of Grafana. Still open in Gitea …" for disable, enable and delete. */
function offboardSentence(
  event: AuditEvent,
  base: string,
  byKey: TKey,
  t: (key: TKey, vars?: Record<string, string>) => string,
): string {
  // Older entries have no `by`, and a deleted admin's address is emptied.
  const by = event.details?.by;
  const parts = [by ? t(byKey, { by }) : base];
  const apps: OffboardApp[] = Array.isArray(event.details?.apps) ? event.details.apps : [];
  const names = (result: OffboardApp["result"]) =>
    apps.filter((a) => a.result === result).map((a) => a.app).join(", ");
  const groups: [OffboardApp["result"], TKey][] = [
    ["logged_out", "audit.loggedOutOf"],
    ["suspended", "audit.suspendedIn"],
    ["already_suspended", "audit.alreadySuspendedIn"],
    ["restored", "audit.restoredIn"],
    ["no_account", "audit.noAccountIn"],
    ["failed", event.event_type === "user_enabled" ? "audit.restoreFailedIn" : "audit.logoutFailedFor"],
    ["not_supported", "audit.endsOnItsOwnIn"],
  ];
  for (const [result, key] of groups) {
    const list = names(result);
    if (list) parts.push(t(key, { apps: list }));
  }
  if (event.details?.ai_tools_revoked) {
    parts.push(t("audit.aiToolsRevokedCount", { count: String(event.details.ai_tools_revoked) }));
  }
  if (event.details?.via) parts.push(t("audit.viaAiTool", { tool: String(event.details.via) }));
  if (parts.length === 1) return parts[0];
  return `${parts.map((part) => part.replace(/\.$/, "")).join(". ")}.`;
}

/** Adds which AI tool asked, when the change was an approved AI request. */
function withAiTool(
  event: AuditEvent,
  sentence: string,
  t: (key: TKey, vars?: Record<string, string>) => string,
): string {
  if (!event.details?.via) return sentence;
  return `${sentence}. ${t("audit.viaAiTool", { tool: String(event.details.via) })}`;
}

const AI_ACTIONS = ["deactivate_user", "reactivate_user", "grant_app_access", "remove_app_access"];

/** What an AI tool asked for, to go inside a sentence: "deactivate ola@firma.no". */
function askedFor(event: AuditEvent, t: (key: TKey, vars?: Record<string, string>) => string): string {
  const action = String(event.details?.action ?? "");
  const known = AI_ACTIONS.includes(action) ? action : "deactivate_user";
  const target = event.details?.target;
  return t(`aiTools.asked.${known}` as TKey, {
    // An emptied address means that person was deleted.
    target: target === "" ? t("audit.deletedPersonLower") : String(target ?? "-"),
    app: String(event.details?.app ?? "-"),
  });
}

function present(event: AuditEvent, t: (key: TKey, vars?: Record<string, string>) => string): Presentation {
  const code = event.error_code ?? undefined;
  const app = event.details?.app ?? "-";
  // An emptied address means that person was deleted.
  const by = event.details?.by === "" ? t("audit.deletedPersonLower") : (event.details?.by ?? "");

  switch (event.event_type) {
    case "app_login":
      return {
        labelKey: "audit.appLogin",
        tone: "accent",
        reason: { text: app, tone: "neutral" },
        sentence: t("audit.appLoginDetail", { app }),
        warn: false,
      };
    case "app_login_denied": {
      const reasonKey = code ? DENIAL_REASON_KEYS[code] : undefined;
      return {
        labelKey: "audit.appLoginDenied",
        tone: "danger",
        reason: { text: reasonKey ? t(reasonKey) : app, tone: "danger" },
        sentence: `${t("audit.appLoginDeniedDetail", { app })}${
          reasonKey ? ` - ${t(reasonKey)}` : ""
        }`,
        warn: true,
      };
    }
    case "app_created":
      return {
        labelKey: "audit.appCreated",
        tone: "ok",
        reason: { text: app, tone: "neutral" },
        sentence: t("audit.appCreatedDetail", { app }),
        warn: false,
      };
    case "app_deleted":
      return {
        labelKey: "audit.appDeleted",
        tone: "warn",
        reason: { text: app, tone: "neutral" },
        sentence: t("audit.appDeletedDetail", { app }),
        warn: false,
      };
    case "app_access_granted":
      return {
        labelKey: "audit.appGranted",
        tone: "ok",
        reason: { text: app, tone: "neutral" },
        sentence: withAiTool(event, t("audit.appGrantedDetail", { app, by }), t),
        warn: false,
      };
    case "app_account_changed": {
      const action = event.details?.action;
      const known = [
        "created",
        "invited",
        "joined",
        "reactivated",
        "linked",
        "deactivated",
        "invite_withdrawn",
        "failed",
      ];
      const key = (known.includes(action) ? `audit.account.${action}` : "audit.account.failed") as TKey;
      const failed = action === "failed";
      return {
        labelKey: "audit.accountChanged",
        tone: failed ? "danger" : action === "deactivated" || action === "invite_withdrawn" ? "warn" : "ok",
        reason: { text: app, tone: failed ? "danger" : "neutral" },
        sentence: `${t(key, { app })}${failed && code ? ` - ${code}` : ""}`,
        warn: failed,
      };
    }
    case "app_access_revoked":
      return {
        labelKey: "audit.appRevoked",
        tone: "warn",
        reason: { text: app, tone: "neutral" },
        sentence: withAiTool(event, t("audit.appRevokedDetail", { app, by }), t),
        warn: false,
      };
    case "login_failed": {
      const reasonKey = code ? REASON_KEYS[code] : undefined;
      const sentenceKey = code ? ERROR_KEYS[code] : undefined;
      return {
        labelKey: "audit.loginFailed",
        tone: "danger",
        reason: {
          text: reasonKey ? t(reasonKey) : code ? code : t("reason.unknown"),
          tone: "danger",
        },
        sentence: sentenceKey
          ? t(sentenceKey)
          : code
            ? t("auth.generic", { code })
            : t("audit.failedUnknown"),
        warn: true,
      };
    }
    case "user_disabled":
      return {
        labelKey: "audit.userDisabled",
        tone: "warn",
        reason: { text: t("reason.byAdmin"), tone: "neutral" },
        sentence: offboardSentence(event, t("audit.userDisabledDetail"), "audit.disabledBy", t),
        warn: true,
      };
    case "user_enabled":
      return {
        labelKey: "audit.userEnabled",
        tone: "ok",
        reason: { text: t("reason.byAdmin"), tone: "neutral" },
        sentence: offboardSentence(event, t("audit.userEnabledDetail"), "audit.enabledBy", t),
        warn: false,
      };
    case "role_changed": {
      const toAdmin = event.details?.to_role
        ? event.details.to_role === "admin"
        : code
          ? code.endsWith("->admin")
          : false;
      return {
        labelKey: "audit.roleChanged",
        tone: "accent",
        reason: { text: toAdmin ? t("reason.toAdmin") : t("reason.toMember"), tone: "accent" },
        sentence: t("audit.roleChangedDetail"),
        warn: false,
      };
    }
    case "audit_exported":
      return {
        labelKey: "audit.auditExported",
        tone: "neutral",
        reason: { text: "CSV", tone: "neutral" },
        sentence: t("audit.auditExportedDetail", { rows: String(event.details?.rows ?? "") }),
        warn: false,
      };
    case "company_exported":
      return {
        labelKey: "audit.companyExported",
        tone: "neutral",
        reason: { text: "ZIP", tone: "neutral" },
        sentence: t("audit.companyExportedDetail"),
        warn: false,
      };
    case "audit_pruned": {
      const broken = event.details?.chain_ok === false;
      return {
        labelKey: "audit.pruned",
        tone: broken ? "danger" : "neutral",
        reason: null,
        sentence: t(broken ? "audit.prunedBrokenDetail" : "audit.prunedDetail", {
          count: String(event.details?.events ?? ""),
        }),
        warn: broken,
      };
    }
    case "domain_added":
    case "domain_verified":
    case "domain_removed": {
      const domain = event.details?.domain ?? "-";
      const keys = {
        domain_added: ["audit.domainAdded", "audit.domainAddedDetail", "neutral"],
        domain_verified: ["audit.domainVerified", "audit.domainVerifiedDetail", "ok"],
        domain_removed: ["audit.domainRemoved", "audit.domainRemovedDetail", "warn"],
      } as const;
      const [label, detail, tone] = keys[event.event_type];
      return {
        labelKey: label,
        tone,
        reason: { text: domain, tone: "neutral" },
        sentence: t(detail, { domain }),
        warn: false,
      };
    }
    case "sign_in_policy_changed": {
      const on = String(event.details?.require_managed_accounts) === "true";
      return {
        labelKey: "audit.policyChanged",
        tone: "accent",
        reason: { text: on ? t("reason.policyOn") : t("reason.policyOff"), tone: "neutral" },
        sentence: on ? t("audit.policyOnDetail") : t("audit.policyOffDetail"),
        warn: false,
      };
    }
    case "webhook_created":
    case "webhook_deleted": {
      const url = event.details?.url ?? "-";
      let host = url;
      try {
        host = new URL(url).host;
      } catch {
        // keep the raw value
      }
      const created = event.event_type === "webhook_created";
      return {
        labelKey: created ? "audit.webhookCreated" : "audit.webhookDeleted",
        tone: created ? "ok" : "warn",
        reason: { text: host, tone: "neutral" },
        sentence: t(created ? "audit.webhookCreatedDetail" : "audit.webhookDeletedDetail", { url }),
        warn: false,
      };
    }
    case "partner_invited":
    case "partner_invite_revoked":
    case "partner_joined": {
      const raw = event.details?.email ?? event.email;
      const email = raw === "" ? t("audit.deletedPerson") : raw;
      const keys = {
        partner_invited: ["audit.partnerInvited", "audit.partnerInvitedDetail", "neutral"],
        partner_invite_revoked: [
          "audit.partnerInviteRevoked",
          "audit.partnerInviteRevokedDetail",
          "warn",
        ],
        partner_joined: ["audit.partnerJoined", "audit.partnerJoinedDetail", "accent"],
      } as const;
      const [label, detail, tone] = keys[event.event_type];
      return {
        labelKey: label,
        tone,
        reason: { text: t("people.external"), tone: "neutral" },
        sentence: t(detail, { email }),
        warn: false,
      };
    }
    case "user_deleted":
      return {
        labelKey: "audit.userDeleted",
        tone: "warn",
        reason: { text: t("reason.byAdmin"), tone: "neutral" },
        sentence: offboardSentence(event, t("audit.userDeletedDetail"), "audit.deletedBy", t),
        warn: false,
      };
    case "ai_tool_created": {
      const name = String(event.details?.name ?? "-");
      const write = event.details?.access === "read_write";
      return {
        labelKey: "audit.aiToolCreated",
        tone: write ? "warn" : "accent",
        reason: { text: write ? t("reason.readWrite") : t("reason.readOnly"), tone: "neutral" },
        sentence: t(
          event.details?.connected_with === "oauth"
            ? "audit.aiToolConnectedDetail"
            : "audit.aiToolCreatedDetail",
          { name },
        ),
        warn: false,
      };
    }
    case "ai_tool_revoked": {
      const name = String(event.details?.name ?? "-");
      return {
        labelKey: "audit.aiToolRevoked",
        tone: "warn",
        reason: { text: name, tone: "neutral" },
        sentence: t(
          event.details?.reason === "refresh_reused"
            ? "audit.aiToolReusedDetail"
            : "audit.aiToolRevokedDetail",
          { name },
        ),
        warn: false,
      };
    }
    case "ai_tool_used": {
      const name = String(event.details?.via ?? "-");
      const tool = String(event.details?.tool ?? "-");
      return {
        labelKey: "audit.aiToolUsed",
        tone: "neutral",
        reason: { text: name, tone: "neutral" },
        sentence: t("audit.aiToolUsedDetail", { name, tool }),
        warn: false,
      };
    }
    case "ai_approval_changed": {
      const on = event.details?.approval_required === true;
      return {
        labelKey: "audit.aiApprovalChanged",
        tone: on ? "accent" : "warn",
        reason: { text: on ? t("aiTools.approvalOnShort") : t("aiTools.approvalOffShort"), tone: "neutral" },
        sentence: t(on ? "audit.aiApprovalOnDetail" : "audit.aiApprovalOffDetail"),
        warn: false,
      };
    }
    case "ai_tool_changed": {
      const name = String(event.details?.name ?? "-");
      return {
        labelKey: "audit.aiToolChanged",
        tone: "accent",
        reason: { text: name, tone: "neutral" },
        sentence: t("audit.aiToolChangedDetail", { name }),
        warn: false,
      };
    }
    case "ai_action_requested": {
      const name = String(event.details?.via ?? "-");
      return {
        labelKey: "audit.aiActionRequested",
        tone: "warn",
        reason: { text: name, tone: "neutral" },
        sentence: t("audit.aiActionRequestedDetail", { name, what: askedFor(event, t) }),
        warn: false,
      };
    }
    case "ai_action_rejected": {
      const name = String(event.details?.via ?? "-");
      return {
        labelKey: "audit.aiActionRejected",
        tone: "neutral",
        reason: { text: name, tone: "neutral" },
        sentence: t("audit.aiActionRejectedDetail", { name, what: askedFor(event, t) }),
        warn: false,
      };
    }
    case "company_switched":
      return {
        labelKey: "audit.companySwitched",
        tone: "neutral",
        reason: { text: t("people.external"), tone: "neutral" },
        sentence: t("audit.companySwitchedDetail"),
        warn: false,
      };
    default:
      return {
        labelKey: "audit.login",
        tone: "neutral",
        reason: null,
        sentence: t("audit.loginDetail"),
        warn: false,
      };
  }
}

function IdpLabel({ idp, t }: { idp: AuditEvent["idp"]; t: (key: TKey) => string }) {
  return (
    <span className="idp-label">
      {idp === "microsoft" ? (
        <IconMicrosoft width={14} height={14} />
      ) : (
        <IconGoogle width={14} height={14} />
      )}
      {idp === "microsoft" ? t("idp.microsoft") : t("idp.google")}
    </span>
  );
}

export default function AuditTable({ events, emptyTitle, emptyBody, compact = false }: Props) {
  const { lang, t } = useLang();
  const [openId, setOpenId] = useState<string | null>(null);

  if (events.length === 0) {
    return (
      <div className="empty">
        <div className="empty-art" aria-hidden="true">
          <span />
          <span />
          <span />
        </div>
        <h3>{emptyTitle}</h3>
        <p>{emptyBody}</p>
      </div>
    );
  }

  const toggle = (id: string) => setOpenId((current) => (current === id ? null : id));
  // Person, Event, Reason, [IdP], When, chevron
  const columnCount = compact ? 5 : 6;

  return (
    <div className="table-wrap">
      <table className={compact ? "table compact" : "table"}>
        <thead>
          <tr>
            <th className="col-person">{t("table.person")}</th>
            <th>{t("audit.event")}</th>
            <th>{t("audit.reason")}</th>
            {!compact ? <th className="col-optional">{t("audit.idp")}</th> : null}
            <th className="num">{t("audit.when")}</th>
            <th className="col-chevron">
              <span className="sr-only">{t("audit.details")}</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {events.map((event) => {
            const view = present(event, t);
            const open = openId === event.id;
            const exact = formatTimestamp(event.created_at, lang);
            const panelId = `audit-${event.id}`;

            return (
              <Fragment key={event.id}>
                <tr
                  className={open ? "row-click row-open" : "row-click"}
                  onClick={() => toggle(event.id)}
                >
                  <td className="col-person">
                    {event.event_type === "audit_pruned" ? (
                      <div className="person">
                        <Avatar name="Tenant Access" email="" size="sm" />
                        <div className="person-text">
                          <span className="person-name">
                            <span className="name-text">Tenant Access</span>
                          </span>
                        </div>
                      </div>
                    ) : event.email === "" ? (
                      <div className="person">
                        <Avatar name={t("audit.deletedPerson")} email="" size="sm" />
                        <div className="person-text">
                          <span className="person-name">
                            <span className="name-text muted">{t("audit.deletedPerson")}</span>
                          </span>
                        </div>
                      </div>
                    ) : (
                      <div className="person">
                        <Avatar name={event.display_name} email={event.email} size="sm" />
                        <div className="person-text">
                          <span className="person-name">
                            <span className="name-text">
                              {event.display_name || event.email.split("@")[0]}
                            </span>
                          </span>
                          <span className="person-email">{event.email}</span>
                        </div>
                      </div>
                    )}
                  </td>
                  <td>
                    <span className={TONE_CLASS[view.tone]}>{t(view.labelKey)}</span>
                  </td>
                  <td>
                    {view.reason ? (
                      <span className={view.reason.tone === "danger" ? "reason-text reason-bad" : "reason-text"}>
                        {view.reason.text}
                      </span>
                    ) : (
                      <span className="muted">{"-"}</span>
                    )}
                  </td>
                  {!compact ? (
                    <td className="col-optional">
                      {event.event_type === "audit_pruned" ? "-" : <IdpLabel idp={event.idp} t={t} />}
                    </td>
                  ) : null}
                  <td className="num">
                    <Tip label={exact}>{relativeTime(event.created_at, lang)}</Tip>
                  </td>
                  <td className="col-chevron">
                    <button
                      type="button"
                      className="btn-icon"
                      aria-expanded={open}
                      aria-controls={panelId}
                      aria-label={open ? t("audit.collapse") : t("audit.expand")}
                      onClick={(e) => {
                        e.stopPropagation();
                        toggle(event.id);
                      }}
                    >
                      <IconChevron
                        width={15}
                        height={15}
                        className={open ? "chev open" : "chev"}
                      />
                    </button>
                  </td>
                </tr>
                {open ? (
                  <tr className="row-detail" id={panelId}>
                    <td colSpan={columnCount}>
                      <dl className="detail-grid">
                        <div className="wide">
                          <dt>{t("audit.details")}</dt>
                          <dd className={view.warn ? "warn" : undefined}>{view.sentence}</dd>
                        </div>
                        <div>
                          <dt>{t("audit.code")}</dt>
                          <dd>{event.error_code ? <code>{event.error_code}</code> : "-"}</dd>
                        </div>
                        <div>
                          <dt>{t("audit.idp")}</dt>
                          <dd>
                            {event.event_type === "audit_pruned" ? (
                              "-"
                            ) : (
                              <IdpLabel idp={event.idp} t={t} />
                            )}
                          </dd>
                        </div>
                        <div>
                          <dt>{t("audit.ip")}</dt>
                          <dd className="mono">{event.ip_address || "-"}</dd>
                        </div>
                        <div>
                          <dt>{t("audit.time")}</dt>
                          <dd>{exact}</dd>
                        </div>
                      </dl>
                    </td>
                  </tr>
                ) : null}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
