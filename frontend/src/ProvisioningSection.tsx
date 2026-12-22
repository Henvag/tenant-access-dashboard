import { FormEvent, useEffect, useState } from "react";
import {
  AppAccount,
  AppAccountStatus,
  ProvisionInput,
  ProvisionKind,
  clearAppProvisioning,
  listAppAccounts,
  RegisteredApp,
  setAppProvisioning,
  syncAppAccounts,
} from "./api";
import CopyButton from "./CopyButton";
import { formatTimestamp, messageForApiError } from "./format";
import { TKey, useLang } from "./i18n";

const STATUS: Record<AppAccountStatus, { key: TKey; pill: string }> = {
  pending: { key: "provision.status.pending", pill: "pill" },
  invited: { key: "provision.status.invited", pill: "pill" },
  active: { key: "provision.status.active", pill: "pill pill-ok" },
  deactivated: { key: "provision.status.deactivated", pill: "pill pill-warn" },
  none: { key: "provision.status.none", pill: "pill" },
  failed: { key: "provision.status.failed", pill: "pill pill-danger" },
};

const APP_NAMES: Record<ProvisionKind, string> = { slack: "Slack", zoom: "Zoom" };

/** Kept in step with GRANULAR_SCOPES in backend/app/provisioning/zoom.py. */
const ZOOM_SCOPES = [
  "user:read:user:admin",
  "user:write:user:admin",
  "user:update:status:admin",
  "user:delete:user:admin",
];

/** Which app this is before it is connected. Accounts-only apps don't say, so guess and let them pick. */
function guessKind(app: RegisteredApp): ProvisionKind {
  return /zoom/i.test(`${app.name} ${app.launch_url ?? ""}`) ? "zoom" : "slack";
}

/** Create people's accounts in Slack or Zoom when they get access, deactivate them when it ends. */
export default function ProvisioningSection({
  app,
  onUpdated,
}: {
  app: RegisteredApp;
  onUpdated: (app: RegisteredApp) => void;
}) {
  const { lang, t } = useLang();
  // A SAML app is Slack here (see canProvision); its kind isn't a choice.
  const fixedKind = app.provision_kind ?? (app.protocol === "saml" ? "slack" : null);
  const [pickedKind, setPickedKind] = useState<ProvisionKind>(() => guessKind(app));
  const kind = fixedKind ?? pickedKind;
  const appName = APP_NAMES[kind];
  const [token, setToken] = useState("");
  const [accountId, setAccountId] = useState("");
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [accounts, setAccounts] = useState<AppAccount[] | null>(null);
  const connected = app.provision_kind !== null;

  function fail(err: unknown) {
    setError(messageForApiError(err instanceof Error ? err.message : "generic", lang, { app: appName }));
  }

  useEffect(() => {
    if (!connected) {
      setAccounts(null);
      return;
    }
    let cancelled = false;
    listAppAccounts(app.id)
      .then((rows) => !cancelled && setAccounts(rows))
      .catch((err) => !cancelled && fail(err));
    return () => {
      cancelled = true;
    };
  }, [app.id, connected]);

  async function run(action: () => Promise<void>) {
    setPending(true);
    setError(null);
    try {
      await action();
    } catch (err) {
      fail(err);
    } finally {
      setPending(false);
    }
  }

  function connect(event: FormEvent) {
    event.preventDefault();
    const input: ProvisionInput =
      kind === "zoom"
        ? {
            kind,
            account_id: accountId.trim(),
            client_id: clientId.trim(),
            client_secret: clientSecret.trim(),
          }
        : { kind, token: token.trim() };
    void run(async () => {
      onUpdated(await setAppProvisioning(app.id, input));
      setToken("");
      setClientSecret("");
    });
  }

  function errorText(code: string | null): string | null {
    if (!code) return null;
    const text = messageForApiError(code, lang, { app: appName });
    if (text !== code) return text;
    return t("provision.errorCode", { app: appName, code: code.replace(/^(slack|zoom)_/, "") });
  }

  return (
    <section className="signout-section">
      <h3>{t("provision.title", { app: appName })}</h3>
      <p className="hint">{t(kind === "zoom" ? "provision.zoom.hint" : "provision.slack.hint")}</p>
      {kind === "zoom" ? <p className="hint">{t("provision.zoom.licence")}</p> : null}
      {error ? (
        <p className="banner error" role="alert">
          {error}
        </p>
      ) : null}
      {connected ? (
        <>
          <div className="signout-connected">
            <div>
              <strong>{t("provision.connected", { app: appName })}</strong>
              {app.provision_key_hint ? (
                <p className="hint">{t("signout.keyEnding", { hint: app.provision_key_hint })}</p>
              ) : null}
            </div>
            <div className="provision-actions">
              <button
                type="button"
                className="btn btn-ghost"
                disabled={pending}
                onClick={() => void run(async () => setAccounts(await syncAppAccounts(app.id)))}
              >
                {t("provision.sync")}
              </button>
              <button
                type="button"
                className="btn btn-ghost"
                disabled={pending}
                onClick={() => {
                  if (!window.confirm(t("provision.removeConfirm", { app: appName }))) return;
                  void run(async () => onUpdated(await clearAppProvisioning(app.id)));
                }}
              >
                {t("signout.remove")}
              </button>
            </div>
          </div>
          {accounts === null ? null : accounts.length === 0 ? (
            <p className="hint">{t("provision.noAccounts")}</p>
          ) : (
            <ul className="provision-list">
              {accounts.map((row, index) => (
                <li key={`${row.email}-${index}`}>
                  <div>
                    <span>{row.email || t("audit.deletedPerson")}</span>
                    <small className="hint">
                      {row.queued
                        ? t("provision.queued")
                        : row.synced_at
                          ? t("provision.checked", { when: formatTimestamp(row.synced_at, lang) })
                          : null}
                      {row.last_error ? ` ${errorText(row.last_error)}` : null}
                    </small>
                  </div>
                  <span className={STATUS[row.status]?.pill ?? "pill"}>
                    {t(STATUS[row.status]?.key ?? "provision.status.pending")}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </>
      ) : (
        <form onSubmit={connect} className="app-form">
          {fixedKind === null ? (
            <label className="field">
              <span>{t("provision.kind")}</span>
              <select
                value={kind}
                onChange={(e) => {
                  setPickedKind(e.target.value as ProvisionKind);
                  setError(null);
                }}
              >
                <option value="slack">Slack</option>
                <option value="zoom">Zoom</option>
              </select>
            </label>
          ) : null}
          {kind === "zoom" ? (
            <>
              <p className="hint">{t("provision.zoom.keysHint")}</p>
              <div className="provision-scopes">
                <span className="kv-label">{t("provision.zoom.scopes")}</span>
                {ZOOM_SCOPES.map((scope) => (
                  <div className="kv-row provision-scope" key={scope}>
                    <code className="mono">{scope}</code>
                    <CopyButton value={scope} />
                  </div>
                ))}
              </div>
              <label className="field">
                <span>{t("provision.zoom.accountId")}</span>
                <input
                  value={accountId}
                  onChange={(e) => setAccountId(e.target.value)}
                  autoComplete="off"
                  spellCheck={false}
                  required
                />
              </label>
              <label className="field">
                <span>{t("provision.zoom.clientId")}</span>
                <input
                  value={clientId}
                  onChange={(e) => setClientId(e.target.value)}
                  autoComplete="off"
                  spellCheck={false}
                  required
                />
              </label>
              <label className="field">
                <span>{t("provision.zoom.clientSecret")}</span>
                <input
                  value={clientSecret}
                  onChange={(e) => setClientSecret(e.target.value)}
                  type="password"
                  autoComplete="off"
                  required
                />
              </label>
            </>
          ) : (
            <label className="field">
              <span>{t("provision.slack.token")}</span>
              <input
                value={token}
                onChange={(e) => setToken(e.target.value)}
                type="password"
                autoComplete="off"
                placeholder="xoxp-…"
                required
              />
              <small>{t("provision.slack.tokenHint")}</small>
            </label>
          )}
          <div className="modal-actions">
            <button type="submit" className="btn btn-primary" disabled={pending}>
              {pending ? t("signout.checking") : t("signout.connect")}
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
