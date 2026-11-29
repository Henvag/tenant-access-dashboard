import { AuditEvent } from "./api";
import { useLang } from "./i18n";
import Tip from "./Tooltip";

const SIGN_INS = new Set(["login", "app_login"]);

type Day = { start: number; label: string; full: string; count: number | null };

/**
 * People who signed in on each of the last 7 days, from the audit events already loaded.
 * `complete` is false when the list was cut at its limit: days older than the oldest
 * loaded event are then unknown and drawn empty, never as zero.
 */
function lastSevenDays(events: AuditEvent[], complete: boolean, locale: string, now = new Date()): Day[] {
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const oldest = events.length ? Math.min(...events.map((e) => new Date(e.created_at).getTime())) : now.getTime();
  const days: Day[] = [];
  for (let i = 6; i >= 0; i -= 1) {
    const date = new Date(today);
    date.setDate(date.getDate() - i);
    const start = date.getTime();
    const next = new Date(date);
    next.setDate(next.getDate() + 1);
    const known = complete || oldest <= start;
    const people = new Set(
      events
        .filter((e) => SIGN_INS.has(e.event_type))
        .filter((e) => {
          const at = new Date(e.created_at).getTime();
          return at >= start && at < next.getTime();
        })
        .map((e) => e.email.toLowerCase()),
    );
    days.push({
      start,
      label: date.toLocaleDateString(locale, { weekday: "narrow" }),
      full: date.toLocaleDateString(locale, { weekday: "long", day: "numeric", month: "short" }),
      count: known ? people.size : null,
    });
  }
  return days;
}

/** Seven thin bars under "Active this week": how many people signed in each day. */
export default function WeekActivity({ events, complete }: { events: AuditEvent[]; complete: boolean }) {
  const { t, locale } = useLang();
  const days = lastSevenDays(events, complete, locale);
  const describe = (d: Day) =>
    `${d.full}: ${
      d.count === null
        ? t("week.unknown")
        : t(d.count === 1 ? "week.person" : "week.people", { count: d.count })
    }`;
  const max = Math.max(1, ...days.map((d) => d.count ?? 0));
  const summary = days.map(describe).join(", ");

  return (
    <div className="week" role="img" aria-label={`${t("week.label")}. ${summary}`}>
      {days.map((d) => (
        <Tip
          key={d.start}
          className="week-day"
          label={describe(d)}
        >
          <span className="week-track" aria-hidden="true">
            {d.count === null ? (
              <span className="week-bar week-bar-unknown" />
            ) : d.count > 0 ? (
              <span className="week-bar" style={{ height: `${Math.max(12, (d.count / max) * 100)}%` }} />
            ) : null}
          </span>
          <span className="week-label" aria-hidden="true">
            {d.label}
          </span>
        </Tip>
      ))}
    </div>
  );
}
