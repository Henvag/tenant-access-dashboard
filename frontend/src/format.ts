import { Lang, LOCALES, TKey, translate } from "./i18n";

const AUTH_ERROR_KEYS: Record<string, TKey> = {
  no_tenant: "auth.no_tenant",
  invalid_domain: "auth.invalid_domain",
  domain_mismatch: "auth.domain_mismatch",
  missing_claims: "auth.missing_claims",
  unverified_email: "auth.unverified_email",
  identity_conflict: "auth.identity_conflict",
  user_disabled: "auth.user_disabled",
  seat_limit_reached: "auth.seat_limit_reached",
  oidc_failed: "auth.oidc_failed",
  app_unknown_client: "auth.app_unknown_client",
  app_invalid_redirect: "auth.app_invalid_redirect",
  saml_bad_request: "auth.saml_bad_request",
  saml_wrong_app: "auth.saml_wrong_app",
  saml_wrong_acs: "auth.saml_wrong_acs",
  invite_not_found: "error.invite_not_found",
  demo_unavailable: "auth.demo_unavailable",
  managed_account_required: "auth.managed_account_required",
};

const DENIAL_KEYS: Record<string, TKey> = {
  not_assigned: "denied.not_assigned",
  admins_only: "denied.admins_only",
  user_disabled: "denied.user_disabled",
  wrong_tenant: "denied.wrong_tenant",
  app_disabled: "denied.app_disabled",
  app_not_set_up: "denied.app_not_set_up",
};

/** Result of an app sign-in attempt that was refused at /oauth/authorize. */
export type AppDenial = { app: string; reason: string | null };

export function messageForAppDenial(denial: AppDenial, lang: Lang): string {
  const head = translate(lang, "auth.app_access_denied", { app: denial.app });
  const key = denial.reason ? DENIAL_KEYS[denial.reason] : undefined;
  return key ? `${head} ${translate(lang, key)}` : head;
}

const API_ERROR_KEYS: Record<string, TKey> = {
  signout_https_required: "error.signout_https_required",
  signout_url_invalid: "error.signout_url_invalid",
  signout_url_private: "error.signout_url_private",
  signout_dns_failed: "error.signout_dns_failed",
  signout_unreachable: "error.signout_unreachable",
  signout_key_rejected: "error.signout_key_rejected",
  signout_key_read_only: "error.signout_key_read_only",
  signout_not_admin: "error.signout_not_admin",
  signout_app_error: "error.signout_app_error",
  provision_key_rejected: "error.provision_key_rejected",
  provision_unreachable: "error.provision_unreachable",
  provision_app_down: "error.provision_unreachable",
  provision_app_error: "error.provision_app_error",
  provision_rate_limited: "error.provision_rate_limited",
  provision_not_set_up: "error.provision_not_set_up",
  provision_invite_gone: "error.provision_invite_gone",
  provision_check_by_hand: "error.provision_check_by_hand",
  zoom_key_rejected: "error.zoom_key_rejected",
  zoom_scope_missing: "error.zoom_scope_missing",
  zoom_email_taken: "error.zoom_email_taken",
  zoom_user_limit: "error.zoom_user_limit",
  zoom_admin_account: "error.zoom_admin_account",
  zoom_upcoming_event: "error.zoom_upcoming_event",
  tenant_exists: "error.tenant_exists",
  name_required: "error.name_required",
  domain_url: "error.domain_url",
  domain_invalid: "error.domain_invalid",
  not_signed_in: "error.not_signed_in",
  admin_required: "error.admin_required",
  user_not_found: "error.user_not_found",
  cannot_disable_self: "error.cannot_disable_self",
  cannot_disable_last_admin: "error.cannot_disable_last_admin",
  user_disabled: "error.user_disabled",
  cannot_disable_owner: "error.cannot_disable_owner",
  cannot_disable_admin: "error.cannot_disable_admin",
  owner_required: "error.owner_required",
  rate_limited: "error.rate_limited",
  cannot_change_own_role: "error.cannot_change_own_role",
  cannot_change_owner_role: "error.cannot_change_owner_role",
  cannot_demote_last_admin: "error.cannot_demote_last_admin",
  load_people: "error.load_people",
  domain_consumer: "error.domain_consumer",
  domain_exists: "error.domain_exists",
  domain_taken: "error.domain_taken",
  domain_limit_reached: "error.domain_limit_reached",
  own_domain: "error.own_domain",
  already_member: "error.already_member",
  already_invited: "error.already_invited",
  outside_admin_limit: "error.outside_admin_limit",
  invalid_email: "error.invalid_email",
  outside_admin_role_fixed: "error.outside_admin_role_fixed",
  company_not_found: "error.company_not_found",
  cannot_delete_owner: "error.cannot_delete_owner",
  confirm_mismatch: "error.confirm_mismatch",
  billing_cancel_failed: "error.billing_cancel_failed",
  domain_not_found: "error.domain_not_found",
  dns_record_missing: "error.dns_record_missing",
  dns_lookup_failed: "error.dns_lookup_failed",
  personal_workspace_domains: "error.personal_workspace_domains",
  webhook_url_private: "error.webhook_url_private",
  webhook_url_invalid: "error.webhook_url_invalid",
  webhook_limit_reached: "error.webhook_limit_reached",
  webhook_event_unknown: "error.webhook_event_unknown",
  webhook_not_found: "error.webhook_not_found",
  app_not_found: "error.app_not_found",
  app_limit_reached: "error.app_limit_reached",
  logo_type: "error.logo_type",
  logo_svg: "error.logo_svg",
  logo_too_large: "error.logo_too_large",
  ai_tool_limit_reached: "error.ai_tool_limit_reached",
  ai_tool_not_found: "error.ai_tool_not_found",
  request_approved: "error.request_approved",
  request_rejected: "error.request_rejected",
  request_expired: "error.request_expired",
  request_not_found: "error.request_not_found",
  app_not_assigned: "error.app_not_assigned",
  person_deactivated: "error.person_deactivated",
  expiry_not_allowed: "error.expiry_not_allowed",
  https_url_required: "error.https_url_required",
  unknown_provider: "error.unknown_provider",
  model_not_allowed: "error.model_not_allowed",
  agent_key_required: "error.agent_key_required",
  agent_chat_failed: "error.agent_chat_failed",
  ask_not_configured: "error.ask_not_configured",
  ask_rate_limited: "error.ask_rate_limited",
  ask_daily_limit: "error.ask_daily_limit",
  ask_turned_off: "error.ask_turned_off",
  policy_not_supported: "error.policy_not_supported",
  seat_limit_reached: "error.seat_limit_reached",
  stripe_unconfigured: "error.stripe_unconfigured",
  vipps_unconfigured: "error.vipps_unconfigured",
  card_subscription_active: "error.card_subscription_active",
  stripe_price_unconfigured: "error.stripe_price_unconfigured",
  no_stripe_customer: "error.no_stripe_customer",
  load_billing: "error.load_billing",
  checkout_failed: "error.checkout_failed",
  portal_failed: "error.portal_failed",
  email_domain_mismatch: "error.email_domain_mismatch",
  invite_not_found: "error.invite_not_found",
  tenant_missing: "error.tenant_missing",
  demo_read_only: "error.demo_read_only",
  ...AUTH_ERROR_KEYS,
};

export function messageForAuthError(code: string | null, lang: Lang): string | null {
  if (!code) return null;
  const key = AUTH_ERROR_KEYS[code];
  return key ? translate(lang, key) : translate(lang, "auth.generic", { code });
}

export function messageForDashboardError(code: string, lang: Lang): string {
  if (API_ERROR_KEYS[code] || code.startsWith("request_failed:")) {
    return messageForApiError(code, lang);
  }
  return messageForAuthError(code, lang) ?? messageForApiError(code, lang);
}

/** ``vars`` fills in texts that name something, such as the app in the provisioning errors. */
export function messageForApiError(
  codeOrMessage: string,
  lang: Lang,
  vars?: Record<string, string>,
): string {
  const key = API_ERROR_KEYS[codeOrMessage];
  if (key) return translate(lang, key, vars);
  const failed = codeOrMessage.match(/^request_failed:(\d+)$/);
  if (failed) {
    return translate(lang, "error.request_failed", { status: failed[1] });
  }
  // Pydantic may return "Value error, domain_invalid"
  const match = codeOrMessage.match(
    /\b(tenant_exists|name_required|domain_url|domain_invalid|https_url_required|logo_type|logo_svg|logo_too_large|expiry_not_allowed|unknown_provider|model_not_allowed|agent_key_required|policy_not_supported|demo_read_only)\b/,
  );
  if (match) {
    const mapped = API_ERROR_KEYS[match[1]];
    if (mapped) return translate(lang, mapped);
  }
  return codeOrMessage || translate(lang, "error.generic");
}

export function planNearLimit(used: number, max: number): boolean {
  if (max <= 0) return false;
  return used >= max || used / max >= 0.8;
}

export function formatTimestamp(value: string | null, lang: Lang): string {
  if (!value) return translate(lang, "time.never");
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return translate(lang, "time.unknown");
  return date.toLocaleString(LOCALES[lang], {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

/** A date without the time, such as "21 Jan 2027". */
export function formatDay(value: string, lang: Lang): string {
  return new Date(value).toLocaleDateString(LOCALES[lang], { dateStyle: "medium" });
}

export function relativeTime(value: string | null, lang: Lang, now: number = Date.now()): string {
  if (!value) return translate(lang, "time.never");
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return translate(lang, "time.unknown");

  const locale = LOCALES[lang];
  const diffSeconds = Math.round((date.getTime() - now) / 1000);
  const abs = Math.abs(diffSeconds);
  const rtf = new Intl.RelativeTimeFormat(locale, { numeric: "auto" });

  if (abs < 45) return translate(lang, "time.justNow");
  if (abs < 3600) return rtf.format(Math.round(diffSeconds / 60), "minute");
  if (abs < 86400) return rtf.format(Math.round(diffSeconds / 3600), "hour");
  if (abs < 86400 * 7) return rtf.format(Math.round(diffSeconds / 86400), "day");
  if (abs < 86400 * 30) return rtf.format(Math.round(diffSeconds / (86400 * 7)), "week");
  return date.toLocaleDateString(locale, { dateStyle: "medium" });
}

export function isWithinDays(value: string | null, days: number, now: number = Date.now()): boolean {
  if (!value) return false;
  const time = new Date(value).getTime();
  if (Number.isNaN(time)) return false;
  return now - time <= days * 86400 * 1000;
}

export function initials(name: string | null, email: string): string {
  const source = (name ?? "").trim();
  if (source) {
    const parts = source.split(/\s+/).filter(Boolean);
    const first = parts[0]?.[0] ?? "";
    const last = parts.length > 1 ? parts[parts.length - 1]?.[0] ?? "" : "";
    return (first + last).toUpperCase();
  }
  return email.slice(0, 2).toUpperCase();
}

/** Gmail/Outlook users get a private workspace keyed by their whole address. */
export function isPersonalWorkspace(workspaceDomain: string): boolean {
  return workspaceDomain.includes("@");
}

/** "@acme.com" for a company, the address itself for a private workspace. */
export function workspaceLabel(workspaceDomain: string): string {
  return isPersonalWorkspace(workspaceDomain) ? workspaceDomain : `@${workspaceDomain}`;
}
