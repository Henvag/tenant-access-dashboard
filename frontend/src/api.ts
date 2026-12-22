export const API_BASE =
  import.meta.env.VITE_API_URL ?? (import.meta.env.DEV ? "http://localhost:8000" : "");

export type UserRole = "admin" | "user";

export type Me = {
  id: string;
  email: string;
  display_name: string | null;
  role: UserRole;
  tenant_id: string;
  tenant_name: string;
  workspace_domain: string;
  last_login_at: string | null;
  disabled: boolean;
  is_owner: boolean;
  plan: "free" | "team" | "business";
  max_apps: number;
  max_users: number;
  audit_retention_days: number;
  has_logo: boolean;
  has_ask: boolean;
  /** Signed in through the public read-only demo. */
  demo?: boolean;
  /** An outside admin in this company (partner mode). */
  external?: boolean;
};

export type TenantUser = {
  id: string;
  email: string;
  display_name: string | null;
  role: UserRole;
  last_login_at: string | null;
  disabled: boolean;
  is_owner: boolean;
  /** Outside admin from another company; uses no seat. */
  external?: boolean;
};

type ApiErrorBody = {
  detail?: string | { msg?: string }[];
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (init?.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    cache: "no-store",
    credentials: "include",
    headers,
  });

  if (response.status === 204) {
    return undefined as T;
  }

  const data = (await response.json().catch(() => ({}))) as T & ApiErrorBody;
  if (!response.ok) {
    throw new Error(formatDetail(data.detail) || `request_failed:${response.status}`);
  }
  return data;
}

function formatDetail(detail: ApiErrorBody["detail"]): string {
  if (!detail) return "";
  if (typeof detail === "string") return detail;
  return detail.map((item) => item.msg).filter(Boolean).join(", ");
}

export type AuditEventType =
  | "login"
  | "login_failed"
  | "user_disabled"
  | "user_enabled"
  | "role_changed"
  | "app_created"
  | "app_deleted"
  | "app_access_granted"
  | "app_access_revoked"
  | "audit_exported"
  | "domain_added"
  | "domain_verified"
  | "domain_removed"
  | "sign_in_policy_changed"
  | "webhook_created"
  | "webhook_deleted"
  | "partner_invited"
  | "partner_invite_revoked"
  | "partner_joined"
  | "company_switched"
  | "user_deleted"
  | "app_account_changed"
  | "ai_tool_created"
  | "ai_tool_revoked"
  | "ai_tool_used"
  | "ai_action_requested"
  | "ai_action_rejected"
  | "ai_tool_changed"
  | "ai_approval_changed"
  | "audit_pruned"
  | "company_exported"
  | "app_login"
  | "app_login_denied";

export type AuditEvent = {
  id: string;
  email: string;
  display_name: string | null;
  event_type: AuditEventType;
  idp: "google" | "microsoft";
  error_code: string | null;
  ip_address: string | null;
  // Mostly strings. Disable and delete entries also carry `apps`.
  details: Record<string, any> | null;
  created_at: string;
};

export type OffboardResult =
  | "logged_out"
  | "suspended"
  | "already_suspended"
  | "restored"
  | "no_account"
  | "failed"
  | "not_supported";

/** One app in a disable or delete audit entry. */
export type OffboardApp = { app: string; client_id: string; result: OffboardResult };

export type AccessPolicy = "everyone" | "admins" | "assigned";

export type AppProtocol = "oidc" | "saml";
export type SamlNameId = "email" | "persistent";

export type RegisteredApp = {
  id: string;
  name: string;
  client_id: string;
  redirect_uris: string[];
  launch_url: string | null;
  backchannel_logout_uri: string | null;
  signout_kind: SignoutKind | null;
  signout_base_url: string | null;
  signout_key_hint: string | null;
  provision_kind: ProvisionKind | null;
  provision_key_hint: string | null;
  protocol: AppProtocol;
  saml_entity_id: string | null;
  saml_acs_url: string | null;
  saml_nameid: SamlNameId | null;
  saml_sso_url: string | null;
  saml_issuer: string | null;
  saml_metadata_url: string | null;
  saml_certificate_url: string | null;
  access_policy: AccessPolicy;
  disabled: boolean;
  created_at: string;
  grant_count: number;
};

export type RegisteredAppWithSecret = RegisteredApp & { client_secret: string };

export type MyApp = {
  id: string;
  name: string;
  launch_url: string | null;
  /** Null for apps people only get an account in (no sign-in through us). */
  protocol: AppProtocol | null;
  access_policy: AccessPolicy;
};

export type AppInput = {
  name: string;
  /** Left out for apps people only get an account in (Zoom). */
  redirect_uris?: string[];
  launch_url: string | null;
  backchannel_logout_uri?: string | null;
  access_policy: AccessPolicy;
  /** SAML apps (Slack, Zoom, ...): no redirect URIs, an entity ID and ACS URL instead. */
  protocol?: AppProtocol;
  saml_entity_id?: string;
  saml_acs_url?: string;
  saml_nameid?: SamlNameId;
};

export type SignoutKind = "grafana" | "outline" | "gitea";

/** Store an admin key the server uses to sign people out of this app. Checked before saving. */
export function setAppSignout(
  appId: string,
  input: { kind: SignoutKind; base_url: string; secret: string },
): Promise<RegisteredApp> {
  return request<RegisteredApp>(`/apps/${appId}/signout`, {
    method: "PUT",
    body: JSON.stringify(input),
  });
}

export function clearAppSignout(appId: string): Promise<RegisteredApp> {
  return request<RegisteredApp>(`/apps/${appId}/signout`, { method: "DELETE" });
}

export type ProvisionKind = "slack" | "zoom";

/** What each app needs before we can manage its accounts. */
export type ProvisionInput =
  | { kind: "slack"; token: string }
  | { kind: "zoom"; account_id: string; client_id: string; client_secret: string };

export type AppAccountStatus =
  | "pending"
  | "invited"
  | "active"
  | "deactivated"
  | "none"
  | "failed";

/** A person's account in an app we create and deactivate (Slack, Zoom). */
export type AppAccount = {
  email: string;
  user_id: string | null;
  status: AppAccountStatus;
  last_error: string | null;
  synced_at: string | null;
  queued: boolean;
};

/** Save the app's provisioning keys. Checked first; then everyone with access is checked. */
export function setAppProvisioning(
  appId: string,
  input: ProvisionInput,
): Promise<RegisteredApp> {
  return request<RegisteredApp>(`/apps/${appId}/provisioning`, {
    method: "PUT",
    body: JSON.stringify(input),
  });
}

export function clearAppProvisioning(appId: string): Promise<RegisteredApp> {
  return request<RegisteredApp>(`/apps/${appId}/provisioning`, { method: "DELETE" });
}

export async function listAppAccounts(appId: string): Promise<AppAccount[]> {
  return (await request<{ accounts: AppAccount[] }>(`/apps/${appId}/accounts`)).accounts;
}

export async function syncAppAccounts(appId: string): Promise<AppAccount[]> {
  return (
    await request<{ accounts: AppAccount[] }>(`/apps/${appId}/provisioning/sync`, {
      method: "POST",
    })
  ).accounts;
}

export function listApps(): Promise<RegisteredApp[]> {
  return request<RegisteredApp[]>("/apps");
}

export function listMyApps(): Promise<MyApp[]> {
  return request<MyApp[]>("/apps/mine");
}

export function createApp(input: AppInput): Promise<RegisteredAppWithSecret> {
  return request<RegisteredAppWithSecret>("/apps", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function patchApp(
  appId: string,
  patch: Partial<AppInput> & {
    disabled?: boolean;
    clear_launch_url?: boolean;
    clear_backchannel_logout_uri?: boolean;
  },
): Promise<RegisteredApp> {
  return request<RegisteredApp>(`/apps/${appId}`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
}

export function deleteApp(appId: string): Promise<void> {
  return request<void>(`/apps/${appId}`, { method: "DELETE" });
}

export function rotateAppSecret(appId: string): Promise<{ client_secret: string }> {
  return request<{ client_secret: string }>(`/apps/${appId}/rotate-secret`, { method: "POST" });
}

export function getAppGrants(appId: string): Promise<AppGrants> {
  return request<AppGrants>(`/apps/${appId}/grants`);
}

export function setAppGrants(
  appId: string,
  userIds: string[],
  emails: string[] = [],
): Promise<AppGrants> {
  return request<AppGrants>(`/apps/${appId}/grants`, {
    method: "PUT",
    body: JSON.stringify({ user_ids: userIds, emails }),
  });
}

export type CompanyInvite = {
  token: string;
  url: string;
  created_at: string;
  /** When the link stops working (30 days after it was made). */
  expires_at: string;
};

export type PublicInvite = {
  tenant_name: string;
  workspace_domain: string;
  has_logo: boolean;
};

export type AppGrants = {
  user_ids: string[];
  pending_emails: string[];
};

export function getCompanyInvite(): Promise<CompanyInvite | null> {
  return request<CompanyInvite | null>("/invites/company");
}

export function ensureCompanyInvite(): Promise<CompanyInvite> {
  return request<CompanyInvite>("/invites/company", { method: "POST" });
}

export function rotateCompanyInvite(): Promise<CompanyInvite> {
  return request<CompanyInvite>("/invites/company/rotate", { method: "POST" });
}

export function lookupPublicInvite(token: string): Promise<PublicInvite> {
  return request<PublicInvite>(`/public/invites/${encodeURIComponent(token)}`);
}

export function issuerUrl(): string {
  return API_BASE || window.location.origin;
}

export function getMe(): Promise<Me> {
  return request<Me>("/auth/me");
}

export function listUsers(): Promise<TenantUser[]> {
  return request<TenantUser[]>("/users");
}

/** An app this person can open, or has signed in to before. */
export type PersonApp = {
  name: string;
  client_id: string;
  has_access: boolean;
  /** The app registered a logout URL, so disabling ends their session there right away. */
  can_log_out: boolean;
  last_used_at: string | null;
};

export function listPersonApps(userId: string): Promise<PersonApp[]> {
  return request<PersonApp[]>(`/users/${userId}/apps`);
}

export function setUserDisabled(userId: string, disabled: boolean): Promise<TenantUser> {
  return request<TenantUser>(`/users/${userId}`, {
    method: "PATCH",
    body: JSON.stringify({ disabled }),
  });
}

/** Owner only. Audit events about the person stay, without their email or IP. */
export function deleteUser(userId: string): Promise<void> {
  return request<void>(`/users/${userId}`, { method: "DELETE" });
}

export function setUserRole(userId: string, role: UserRole): Promise<TenantUser> {
  return request<TenantUser>(`/users/${userId}`, {
    method: "PATCH",
    body: JSON.stringify({ role }),
  });
}

export function listAuditEvents(limit = 50): Promise<AuditEvent[]> {
  return request<AuditEvent[]>(`/audit?limit=${limit}`);
}

/** Download every audit row the plan keeps as a CSV file. */
export type AuditChainCheck = {
  ok: boolean;
  demo: boolean;
  checked: number;
  head_seq: number;
  head_hash: string | null;
  broken_at: number | null;
  problem: "changed" | "missing" | null;
  unsealed: number;
  /** Events up to this number were deleted on schedule. 0: none yet. */
  pruned_through: number;
};

export function verifyAuditChain(): Promise<AuditChainCheck> {
  return request<AuditChainCheck>("/audit/verify");
}

export function downloadAuditCsv(): Promise<void> {
  return downloadFile("/audit/export.csv", "audit.csv");
}

/** Owner only. A ZIP with everything stored for the company. */
export function downloadCompanyExport(): Promise<void> {
  return downloadFile("/company/export.zip", "tenant-access.zip");
}

async function downloadFile(path: string, fallbackName: string): Promise<void> {
  const response = await fetch(`${API_BASE}${path}`, {
    cache: "no-store",
    credentials: "include",
  });
  if (!response.ok) {
    const data = (await response.json().catch(() => ({}))) as ApiErrorBody;
    throw new Error(formatDetail(data.detail) || `request_failed:${response.status}`);
  }
  const blob = await response.blob();
  const disposition = response.headers.get("content-disposition") ?? "";
  const name = disposition.match(/filename="([^"]+)"/)?.[1] ?? fallbackName;
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export type WebhookEndpoint = {
  id: string;
  url: string;
  event_types: string[] | null;
  enabled: boolean;
  secret_hint: string;
  created_at: string;
};

export type WebhookList = {
  endpoints: WebhookEndpoint[];
  event_types: string[];
  max_endpoints: number;
};

export type WebhookDelivery = {
  id: string;
  event_type: string;
  status: "pending" | "succeeded" | "failed";
  attempts: number;
  response_status: number | null;
  last_error: string | null;
  created_at: string;
  last_attempt_at: string | null;
};

export function listWebhooks(): Promise<WebhookList> {
  return request<WebhookList>("/webhooks");
}

export function createWebhook(
  url: string,
  eventTypes: string[] | null,
): Promise<WebhookEndpoint & { secret: string }> {
  return request("/webhooks", {
    method: "POST",
    body: JSON.stringify({ url, event_types: eventTypes }),
  });
}

export function deleteWebhook(id: string): Promise<void> {
  return request<void>(`/webhooks/${id}`, { method: "DELETE" });
}

export function listWebhookDeliveries(id: string): Promise<WebhookDelivery[]> {
  return request<WebhookDelivery[]>(`/webhooks/${id}/deliveries`);
}

export function sendTestWebhook(id: string): Promise<WebhookDelivery> {
  return request<WebhookDelivery>(`/webhooks/${id}/test`, { method: "POST" });
}

export type CompanyDomain = {
  id: string;
  domain: string;
  verified: boolean;
  verified_at: string | null;
  last_checked_at: string | null;
  record_name: string;
  record_value: string;
};

export type CompanyDomains = {
  primary_domain: string;
  personal_workspace: boolean;
  require_managed_accounts: boolean;
  domains: CompanyDomain[];
  max_domains: number;
};

export function listDomains(): Promise<CompanyDomains> {
  return request<CompanyDomains>("/company/domains");
}

export function addDomain(domain: string): Promise<CompanyDomain> {
  return request<CompanyDomain>("/company/domains", {
    method: "POST",
    body: JSON.stringify({ domain }),
  });
}

export function verifyDomain(id: string): Promise<CompanyDomain> {
  return request<CompanyDomain>(`/company/domains/${id}/verify`, { method: "POST" });
}

export function removeDomain(id: string): Promise<void> {
  return request<void>(`/company/domains/${id}`, { method: "DELETE" });
}

export function setSignInPolicy(requireManagedAccounts: boolean): Promise<CompanyDomains> {
  return request<CompanyDomains>("/company/sign-in-policy", {
    method: "PUT",
    body: JSON.stringify({ require_managed_accounts: requireManagedAccounts }),
  });
}


export type Provider = "google" | "microsoft";

/** Start sign-in. With `company`, the sign-in also registers that company
 * for the verified email domain (or a private Gmail/Outlook workspace). */
export function loginUrl(provider: Provider = "google", company?: string): string {
  const params = new URLSearchParams({ provider });
  if (company) params.set("company", company);
  return `${API_BASE}/auth/login?${params.toString()}`;
}

/** POST target that signs a visitor into the read-only sample company. */
export function demoUrl(): string {
  return `${API_BASE}/auth/demo`;
}

export function logoutUrl(): string {
  return `${API_BASE}/auth/logout`;
}

export type BillingPlan = {
  id: "free" | "team" | "business";
  max_users: number;
  max_apps: number;
  audit_retention_days: number;
  price_monthly_nok: number | null;
  price_annual_nok: number | null;
};

export type BillingStatus = {
  plan: "free" | "team" | "business";
  max_users: number;
  max_apps: number;
  audit_retention_days: number;
  users_used: number;
  apps_used: number;
  plan_expires_at: string | null;
  stripe_configured: boolean;
  vipps_enabled: boolean;
  has_stripe_customer: boolean;
  can_manage: boolean;
};

export function listBillingPlans(): Promise<BillingPlan[]> {
  return request<BillingPlan[]>("/billing/plans");
}

export function getBillingStatus(): Promise<BillingStatus> {
  return request<BillingStatus>("/billing/status");
}

export function checkoutBilling(
  plan: "team" | "business",
  method: "card_monthly" | "vipps_annual",
): Promise<{ url: string }> {
  return request<{ url: string }>("/billing/checkout", {
    method: "POST",
    body: JSON.stringify({ plan, method }),
  });
}

export function openBillingPortal(): Promise<{ url: string }> {
  return request<{ url: string }>("/billing/portal", { method: "POST" });
}

export type AiTool = {
  id: string;
  name: string;
  owner_email: string;
  owner_name: string | null;
  mine: boolean;
  can_write: boolean;
  allowed_tools: string[] | null;
  via_oauth: boolean;
  key_hint: string;
  state: "active" | "expired" | "revoked";
  created_at: string;
  expires_at: string;
  last_used_at: string | null;
};

export type AiToolList = {
  mcp_url: string;
  max_tokens: number;
  tools: AiTool[];
  mcp_tools: { name: string; write: boolean; opt_in: boolean }[];
  approval_required: boolean;
};

export function setAiApproval(approval_required: boolean): Promise<{ approval_required: boolean }> {
  return request<{ approval_required: boolean }>("/ai-tools/approval", {
    method: "PUT",
    body: JSON.stringify({ approval_required }),
  });
}

export type AiToolCreated = AiTool & { token: string; mcp_url: string };

export function listAiTools(): Promise<AiToolList> {
  return request<AiToolList>("/ai-tools");
}

export function createAiTool(input: {
  name: string;
  can_write: boolean;
  expires_in_days: number;
  allowed_tools: string[] | null;
}): Promise<AiToolCreated> {
  return request<AiToolCreated>("/ai-tools", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function revokeAiTool(id: string): Promise<void> {
  return request<void>(`/ai-tools/${id}`, { method: "DELETE" });
}

export function limitAiTool(id: string, allowed_tools: string[] | null): Promise<AiTool> {
  return request<AiTool>(`/ai-tools/${id}`, {
    method: "PATCH",
    body: JSON.stringify({ allowed_tools }),
  });
}

export type AiToolAction =
  | "deactivate_user"
  | "reactivate_user"
  | "grant_app_access"
  | "remove_app_access";

export type AiToolRequest = {
  id: string;
  action: AiToolAction;
  tool_name: string;
  requested_by: string | null;
  target_email: string;
  target_name: string | null;
  target_is_admin: boolean;
  app_name: string | null;
  state: "pending" | "approved" | "rejected" | "expired";
  created_at: string;
  expires_at: string;
  decided_at: string | null;
  decided_by: string | null;
};

export function listAiToolRequests(): Promise<AiToolRequest[]> {
  return request<AiToolRequest[]>("/ai-tools/requests");
}

export type BulkResult = { done: number; failed: { email: string; reason: string }[] };

/** Only the requests named in `ids`: one that came in after the page loaded stays waiting. */
export function decideAllAiToolRequests(
  decision: "approve" | "reject",
  ids: string[],
): Promise<BulkResult> {
  return request<BulkResult>(`/ai-tools/requests/${decision}-all`, {
    method: "POST",
    body: JSON.stringify({ ids }),
  });
}

export function decideAiToolRequest(id: string, decision: "approve" | "reject"): Promise<AiToolRequest> {
  return request<AiToolRequest>(`/ai-tools/requests/${id}/${decision}`, { method: "POST" });
}

export type AskStatus = {
  configured: boolean;
  enabled?: boolean;
  source?: "builtin" | "own_key" | null;
  model: string | null;
  key_hint: string | null;
  used_today?: number | null;
  daily_limit?: number | null;
  can_turn_off?: boolean;
};

export function getAskStatus(): Promise<AskStatus> {
  return request<AskStatus>("/ask");
}

export function configureAsk(input: { api_key: string; model: string }): Promise<AskStatus> {
  return request<AskStatus>("/ask", {
    method: "PUT",
    body: JSON.stringify(input),
  });
}

export function clearAsk(): Promise<void> {
  return request<void>("/ask", { method: "DELETE" });
}

export function setAskEnabled(enabled: boolean): Promise<AskStatus> {
  return request<AskStatus>("/ask/enabled", {
    method: "PUT",
    body: JSON.stringify({ enabled }),
  });
}

export function sendAskMessage(
  messages: { role: "user" | "assistant"; content: string }[],
): Promise<{ content: string }> {
  return request<{ content: string }>("/ask/chat", {
    method: "POST",
    body: JSON.stringify({ messages }),
  });
}

export async function uploadCompanyLogo(file: File): Promise<void> {
  const body = new FormData();
  body.append("file", file);
  const response = await fetch(`${API_BASE}/company/logo`, {
    method: "PUT",
    credentials: "include",
    body,
  });
  if (!response.ok) {
    const data = (await response.json().catch(() => ({}))) as { detail?: string };
    throw new Error(typeof data.detail === "string" ? data.detail : `request_failed:${response.status}`);
  }
}

export function clearCompanyLogo(): Promise<void> {
  return request<void>("/company/logo", { method: "DELETE" });
}

/** Owner only. ``confirm`` is the company's email domain, typed by the owner. */
export function deleteCompany(confirm: string): Promise<void> {
  return request<void>("/company", { method: "DELETE", body: JSON.stringify({ confirm }) });
}

export async function fetchCompanyLogo(): Promise<string | null> {
  const response = await fetch(`${API_BASE}/company/logo`, { credentials: "include" });
  if (!response.ok) return null;
  const blob = await response.blob();
  return URL.createObjectURL(blob);
}

/* ---------- Partner mode: outside admins and switching company ---------- */

export type Company = {
  tenant_id: string;
  name: string;
  workspace_domain: string;
  current: boolean;
};

export function listCompanies(): Promise<Company[]> {
  return request<Company[]>("/auth/companies");
}

export function switchCompany(tenantId: string): Promise<{ tenant_id: string }> {
  return request<{ tenant_id: string }>("/auth/switch", {
    method: "POST",
    body: JSON.stringify({ tenant_id: tenantId }),
  });
}

export type PartnerInvite = {
  id: string;
  email: string;
  created_at: string;
  expires_at: string;
};

export type Partners = {
  invites: PartnerInvite[];
  outside_admins: number;
  limit: number;
};

export function listPartners(): Promise<Partners> {
  return request<Partners>("/partners");
}

export function invitePartner(email: string): Promise<PartnerInvite> {
  return request<PartnerInvite>("/partners/invites", {
    method: "POST",
    body: JSON.stringify({ email }),
  });
}

export function revokePartnerInvite(id: string): Promise<void> {
  return request<void>(`/partners/invites/${encodeURIComponent(id)}`, { method: "DELETE" });
}
