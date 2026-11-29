import { FormEvent, useEffect, useState } from "react";
import {
  AiTool,
  AiToolCreated,
  AiToolList,
  AiToolRequest,
  createAiTool,
  decideAiToolRequest,
  limitAiTool,
  listAiToolRequests,
  listAiTools,
  revokeAiTool,
} from "./api";
import CopyButton from "./CopyButton";
import { formatTimestamp, messageForApiError, relativeTime } from "./format";
import { useLang } from "./i18n";

const EXPIRY_DAYS = [30, 90, 365] as const;

function claudeCommand(url: string, token: string): string {
  return `claude mcp add --transport http tenant-access ${url} --header "Authorization: Bearer ${token}"`;
}

function codexConfig(url: string): string {
  return `[mcp_servers.tenant-access]\nurl = "${url}"\nbearer_token_env_var = "TENANT_ACCESS_TOKEN"`;
}

function SetupSteps({ created }: { created: AiToolCreated }) {
  const { t } = useLang();
  const claude = claudeCommand(created.mcp_url, created.token);
  const codex = codexConfig(created.mcp_url);
  const env = `export TENANT_ACCESS_TOKEN=${created.token}`;
  return (
    <div className="ai-tool-setup">
      <p className="ai-tool-setup-head">{t("aiTools.claudeCode")}</p>
      <div className="secret-value">
        <code className="mono secret">{claude}</code>
        <CopyButton value={claude} />
      </div>
      <p className="ai-tool-setup-head">{t("aiTools.codex")}</p>
      <div className="secret-value">
        <code className="mono secret ai-tool-snippet">{codex}</code>
        <CopyButton value={codex} />
      </div>
      <div className="secret-value">
        <code className="mono secret">{env}</code>
        <CopyButton value={env} />
      </div>
      <p className="hint">{t("aiTools.otherClients", { url: created.mcp_url })}</p>
    </div>
  );
}

type McpTool = { name: string; write: boolean };

function ToolPicker({
  tools,
  chosen,
  onChange,
}: {
  tools: McpTool[];
  chosen: string[];
  onChange: (next: string[]) => void;
}) {
  const { t } = useLang();
  return (
    <ul className="check-list event-list">
      {tools.map((tool) => (
        <li key={tool.name}>
          <label className={chosen.includes(tool.name) ? "check-row checked" : "check-row"}>
            <input
              type="checkbox"
              checked={chosen.includes(tool.name)}
              onChange={(event) =>
                onChange(
                  event.target.checked
                    ? [...chosen, tool.name]
                    : chosen.filter((item) => item !== tool.name),
                )
              }
            />
            <span>{t(`aiTools.tool.${tool.name}` as never)}</span>
          </label>
        </li>
      ))}
    </ul>
  );
}

function toolList(names: string[], t: (key: never) => string): string {
  return names.map((name) => t(`aiTools.tool.${name}` as never)).join(", ");
}

function RequestsSection({
  requests,
  busy,
  onDecide,
}: {
  requests: AiToolRequest[];
  busy: string | null;
  onDecide: (row: AiToolRequest, decision: "approve" | "reject") => void;
}) {
  const { lang, t } = useLang();
  if (!requests.length) return null;
  return (
    <div className="ai-tool-requests">
      <h3>{t("aiTools.requestsTitle")}</h3>
      <p className="hint">{t("aiTools.requestsHint")}</p>
      <ul className="app-list">
        {requests.map((row) => {
          const who = row.target_name ? `${row.target_name} (${row.target_email})` : row.target_email;
          return (
            <li className="app-row webhook-row" key={row.id}>
              <div className="app-row-main">
                <div className="app-row-text">
                  <div className="app-row-title">
                    <strong>{t("aiTools.requestDeactivate", { who })}</strong>
                    {row.state === "approved" ? (
                      <span className="pill pill-xs pill-ok">
                        {t("aiTools.stateApproved", { who: row.decided_by ?? "-" })}
                      </span>
                    ) : row.state === "rejected" ? (
                      <span className="pill pill-xs">
                        {t("aiTools.stateRejected", { who: row.decided_by ?? "-" })}
                      </span>
                    ) : row.state === "expired" ? (
                      <span className="pill pill-xs">{t("aiTools.stateExpired")}</span>
                    ) : null}
                  </div>
                  <div className="app-row-meta">
                    <span className="hint">
                      {t("aiTools.requestFrom", { name: row.tool_name, owner: row.requested_by ?? "-" })}
                    </span>
                    <span className="hint">{relativeTime(row.created_at, lang)}</span>
                    {row.state === "pending" ? (
                      <span className="hint">
                        {t("aiTools.requestExpires", { when: formatTimestamp(row.expires_at, lang) })}
                      </span>
                    ) : null}
                  </div>
                </div>
              </div>
              {row.state === "pending" ? (
                <div className="row-actions">
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    disabled={busy !== null}
                    onClick={() => onDecide(row, "reject")}
                  >
                    {t("aiTools.reject")}
                  </button>
                  <button
                    type="button"
                    className="btn btn-danger btn-sm"
                    disabled={busy !== null}
                    onClick={() => onDecide(row, "approve")}
                  >
                    {t("aiTools.approve")}
                  </button>
                </div>
              ) : null}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export default function AiToolsPanel() {
  const { lang, t } = useLang();
  const [data, setData] = useState<AiToolList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [canWrite, setCanWrite] = useState(false);
  const [days, setDays] = useState<number>(90);
  const [created, setCreated] = useState<AiToolCreated | null>(null);
  const [confirmRevoke, setConfirmRevoke] = useState<string | null>(null);
  const [requests, setRequests] = useState<AiToolRequest[]>([]);
  const [limit, setLimit] = useState(false);
  const [chosen, setChosen] = useState<string[]>([]);
  const [editing, setEditing] = useState<string | null>(null);
  const [editChosen, setEditChosen] = useState<string[]>([]);

  useEffect(() => {
    void listAiTools()
      .then(setData)
      .catch((err) => setError(err instanceof Error ? err.message : "error"));
    void listAiToolRequests()
      .then(setRequests)
      .catch(() => setRequests([]));
  }, []);

  function decide(row: AiToolRequest, decision: "approve" | "reject") {
    void run(`request-${row.id}`, async () => {
      try {
        const updated = await decideAiToolRequest(row.id, decision);
        setRequests((current) => current.map((item) => (item.id === row.id ? updated : item)));
      } catch (err) {
        // Someone else may have decided first: show the current state, then the error.
        setRequests(await listAiToolRequests().catch(() => requests));
        throw err;
      }
    });
  }

  async function run(key: string, action: () => Promise<void>) {
    setBusy(key);
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(err instanceof Error ? err.message : "error");
    } finally {
      setBusy(null);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void run("create", async () => {
      const made = await createAiTool({
        name: name.trim(),
        can_write: canWrite,
        expires_in_days: days,
        allowed_tools: limit ? chosen.filter((item) => canWrite || !writeTools.has(item)) : null,
      });
      const { token: _token, mcp_url: _url, ...row } = made;
      setCreated(made);
      setData((current) => (current ? { ...current, tools: [row, ...current.tools] } : current));
      setName("");
      setCanWrite(false);
      setDays(90);
      setLimit(false);
      setChosen([]);
    });
  }

  function startEdit(tool: AiTool) {
    setEditing(tool.id);
    setEditChosen(tool.allowed_tools ?? toolsFor(tool.can_write).map((item) => item.name));
  }

  function saveEdit(tool: AiTool) {
    void run(`limit-${tool.id}`, async () => {
      const all = toolsFor(tool.can_write).map((item) => item.name);
      const next = all.every((item) => editChosen.includes(item)) ? null : editChosen;
      const updated = await limitAiTool(tool.id, next);
      setEditing(null);
      setData((current) =>
        current
          ? { ...current, tools: current.tools.map((row) => (row.id === tool.id ? updated : row)) }
          : current,
      );
    });
  }

  function revoke(tool: AiTool) {
    void run(`revoke-${tool.id}`, async () => {
      await revokeAiTool(tool.id);
      setConfirmRevoke(null);
      if (created?.id === tool.id) setCreated(null);
      setData((current) =>
        current ? { ...current, tools: current.tools.filter((row) => row.id !== tool.id) } : current,
      );
    });
  }

  const activeCount = data ? data.tools.filter((tool) => tool.state === "active").length : 0;
  const mcpTools: McpTool[] = data?.mcp_tools ?? [];
  const writeTools = new Set(mcpTools.filter((tool) => tool.write).map((tool) => tool.name));
  const toolsFor = (write: boolean) => mcpTools.filter((tool) => write || !tool.write);
  const newTools = chosen.filter((item) => canWrite || !writeTools.has(item));

  return (
    <section className="card">
      <div className="card-head">
        <div>
          <h2>{t("aiTools.title")}</h2>
          <p className="hint">{t("aiTools.hint")}</p>
        </div>
      </div>
      {error ? (
        <p className="banner error" role="alert">
          {messageForApiError(error, lang)}
        </p>
      ) : null}
      <RequestsSection requests={requests} busy={busy} onDecide={decide} />
      {created ? (
        <div className="banner info secret-banner ai-tool-banner">
          <p>{t("aiTools.tokenOnce")}</p>
          <div className="secret-value">
            <code className="mono secret">{created.token}</code>
            <CopyButton value={created.token} />
          </div>
          <SetupSteps created={created} />
          <button type="button" className="link" onClick={() => setCreated(null)}>
            {t("apps.done")}
          </button>
        </div>
      ) : null}

      {data && data.tools.length ? (
        <ul className="app-list">
          {data.tools.map((tool) => (
            <li className="app-row webhook-row" key={tool.id}>
              <div className="app-row-main">
                <div className="app-row-text">
                  <div className="app-row-title">
                    <strong>{tool.name}</strong>
                    <span className={tool.can_write ? "pill pill-xs pill-warn" : "pill pill-xs"}>
                      {tool.can_write ? t("aiTools.readWrite") : t("aiTools.readOnly")}
                    </span>
                    {tool.via_oauth ? (
                      <span className="pill pill-xs pill-ok">{t("aiTools.signedIn")}</span>
                    ) : null}
                    {tool.state === "expired" ? (
                      <span className="pill pill-xs pill-danger">{t("aiTools.expired")}</span>
                    ) : null}
                  </div>
                  <div className="app-row-meta">
                    <span className="hint">
                      {tool.mine
                        ? t("aiTools.ownerYou")
                        : t("aiTools.owner", { owner: tool.owner_name || tool.owner_email })}
                    </span>
                    <span className="hint">
                      {tool.last_used_at
                        ? t("aiTools.lastUsed", { when: relativeTime(tool.last_used_at, lang) })
                        : t("aiTools.notUsed")}
                    </span>
                    {tool.state === "active" ? (
                      <span className="hint">
                        {t("aiTools.expires", { when: formatTimestamp(tool.expires_at, lang) })}
                      </span>
                    ) : null}
                    {tool.via_oauth ? null : (
                      <span className="hint">{t("aiTools.endsWith", { hint: tool.key_hint })}</span>
                    )}
                    <span className="hint">
                      {tool.allowed_tools
                        ? t("aiTools.onlyTools", { tools: toolList(tool.allowed_tools, t as never) })
                        : t("aiTools.allTools")}
                    </span>
                  </div>
                  {editing === tool.id ? (
                    <div className="ai-tool-limit">
                      <ToolPicker
                        tools={toolsFor(tool.can_write)}
                        chosen={editChosen}
                        onChange={setEditChosen}
                      />
                      <div className="row-actions">
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          onClick={() => setEditing(null)}
                        >
                          {t("aiTools.cancel")}
                        </button>
                        <button
                          type="button"
                          className="btn btn-primary btn-sm"
                          disabled={busy !== null || editChosen.length === 0}
                          onClick={() => saveEdit(tool)}
                        >
                          {t("aiTools.saveTools")}
                        </button>
                      </div>
                    </div>
                  ) : null}
                </div>
              </div>
              <div className="row-actions">
                {tool.state === "active" && editing !== tool.id ? (
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    disabled={busy !== null}
                    onClick={() => startEdit(tool)}
                  >
                    {t("aiTools.editTools")}
                  </button>
                ) : null}
                {confirmRevoke === tool.id ? (
                  <button
                    type="button"
                    className="btn btn-danger btn-sm"
                    disabled={busy !== null}
                    onClick={() => revoke(tool)}
                  >
                    {t("aiTools.confirmRevoke")}
                  </button>
                ) : (
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    disabled={busy !== null}
                    onClick={() => setConfirmRevoke(tool.id)}
                  >
                    {t("aiTools.revoke")}
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      ) : data ? (
        <p className="hint">{t("aiTools.empty")}</p>
      ) : null}

      {data && activeCount < data.max_tokens ? (
        <form className="webhook-form" onSubmit={submit}>
          <label className="field">
            <span>{t("aiTools.name")}</span>
            <input
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder={t("aiTools.namePlaceholder")}
              maxLength={80}
              autoComplete="off"
              required
            />
          </label>
          <label className="field">
            <span>{t("aiTools.access")}</span>
            <select
              value={canWrite ? "write" : "read"}
              onChange={(event) => setCanWrite(event.target.value === "write")}
            >
              <option value="read">{t("aiTools.readOnlyLong")}</option>
              <option value="write">{t("aiTools.readWriteLong")}</option>
            </select>
          </label>
          <label className="field">
            <span>{t("aiTools.expiry")}</span>
            <select value={days} onChange={(event) => setDays(Number(event.target.value))}>
              {EXPIRY_DAYS.map((value) => (
                <option key={value} value={value}>
                  {t("aiTools.days", { days: String(value) })}
                </option>
              ))}
            </select>
          </label>
          <label className="check-row">
            <input
              type="checkbox"
              checked={limit}
              onChange={(event) => {
                setLimit(event.target.checked);
                if (event.target.checked && chosen.length === 0) {
                  setChosen(mcpTools.map((tool) => tool.name));
                }
              }}
            />
            <span>{t("aiTools.limitTools")}</span>
          </label>
          {limit ? <ToolPicker tools={toolsFor(canWrite)} chosen={newTools} onChange={setChosen} /> : null}
          <button
            type="submit"
            className="btn btn-primary"
            disabled={busy !== null || !name.trim() || (limit && newTools.length === 0)}
          >
            {t("aiTools.create")}
          </button>
        </form>
      ) : null}
      <p className="hint">{t("aiTools.rules")}</p>
    </section>
  );
}
