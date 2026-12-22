import { useState } from "react";
import { downloadCompanyExport } from "./api";
import { messageForApiError } from "./format";
import { useLang } from "./i18n";

/** Owner only. Everything stored for the company, as CSV files in a ZIP. */
export default function ExportCompanyPanel() {
  const { lang, t } = useLang();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function download() {
    setBusy(true);
    setError(null);
    try {
      await downloadCompanyExport();
    } catch (err) {
      setError(messageForApiError(err instanceof Error ? err.message : "generic", lang));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card action-card">
      <div className="card-head">
        <div>
          <h2>{t("export.title")}</h2>
          <p className="hint">{t("export.hint")}</p>
        </div>
        <button type="button" className="btn btn-ghost" onClick={() => void download()} disabled={busy}>
          {busy ? t("audit.exporting") : t("export.button")}
        </button>
      </div>
      {error ? (
        <p className="banner error" role="alert">
          {error}
        </p>
      ) : null}
    </section>
  );
}
