import { useOps } from "../api/hooks";
import { ErrorBox, Loading, Panel } from "../components/ui";
import { date, dateTime, plain } from "../lib/format";

const LEVEL = {
  ok: { cls: "note-good", text: "Everything is up to date." },
  warning: { cls: "note-warn", text: "Something needs attention." },
  error: { cls: "note-bad", text: "The daily run needs action." },
} as const;

const KIND: Record<string, string> = { "load-market": "Market data load", "run-days": "Daily close" };
const STATUS: Record<string, [string, string]> = {
  succeeded: ["Succeeded", "tag-good"],
  nothing_loaded: ["Nothing new", "tag-neutral"],
  failed: ["Failed", "tag-bad"],
  running: ["Running", "tag-warn"],
};

function describe(detail: Record<string, unknown>): string {
  const parts: string[] = [];
  for (const [k, v] of Object.entries(detail)) {
    if (Array.isArray(v)) parts.push(`${k.replace(/_/g, " ")}: ${v.length ? v.join(", ") : "none"}`);
    else if (v !== null && typeof v !== "object") parts.push(`${k.replace(/_/g, " ")}: ${String(v)}`);
  }
  return parts.join(" · ");
}

export function OpsPage() {
  const q = useOps();
  if (q.isLoading) return <div className="page"><Loading /></div>;
  if (q.error || !q.data) return <div className="page"><ErrorBox error={q.error} /></div>;
  const o = q.data;
  return (
    <>
      <section className="head">
        <div className="head-in" style={{ paddingBottom: 18 }}>
          <h1>Operations</h1>
          <div className="muted" style={{ marginTop: 4, fontSize: 13 }}>
            The daily batch loads prices and NAVs, then closes the day for every programme at {o.daily_at} IST. Checked {dateTime(o.checked_at)}; data should be in through {date(o.expected_through)}.
          </div>
        </div>
      </section>
      <main className="page">
        <div className="grid">
          <div className="s12">
            <div className={`note ${LEVEL[o.level].cls}`} role="status" style={{ marginTop: 0 }}>
              <b>{LEVEL[o.level].text}</b>
              {o.problems.length > 0 && <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>{o.problems.map((p, i) => <li key={i}>{p.text}</li>)}</ul>}
            </div>
          </div>
          <Panel flush className="s6" title="Programmes" sub="Days closed against the trading calendar">
            <table className="t">
              <thead><tr><th scope="col">Programme</th><th scope="col">Status</th><th scope="col">Last day closed</th><th scope="col">Behind</th></tr></thead>
              <tbody>
                {o.cohorts.length === 0 ? <tr><td colSpan={4} className="empty">No programmes.</td></tr> : o.cohorts.map((c) => (
                  <tr key={c.id}>
                    <th scope="row">{c.name}</th>
                    <td>{c.status === "active" ? "Running" : c.status === "draft" ? "Draft" : "Closed"}</td>
                    <td className="n">{date(c.last_run_date)}</td>
                    <td className={`n ${c.sessions_behind ? "neg" : ""}`}>{c.status === "active" ? (c.sessions_behind ? `${c.sessions_behind} sessions` : "On time") : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Panel>
          <Panel flush className="s6" title="Data feeds" sub="The latest date loaded for each source">
            <table className="t">
              <thead><tr><th scope="col">Source</th><th scope="col">Latest</th></tr></thead>
              <tbody>
                <tr><th scope="row">Equity and ETF prices (NSE bhavcopy)</th><td className="n">{date(o.data.last_prices)}</td></tr>
                <tr><th scope="row">FX reference rates</th><td className="n">{date(o.data.last_fx)}</td></tr>
                <tr><th scope="row">Trading calendar runs to</th><td className="n">{date(o.data.calendar_end)}</td></tr>
                {o.schemes.map((s) => (
                  <tr key={s.id}><th scope="row">NAV, {s.name}</th><td className="n">{date(s.last_nav)}</td></tr>
                ))}
                {o.schemes.map((s) => (
                  <tr key={`${s.id}-b`}><th scope="row">Benchmark, {s.benchmark}</th><td className="n">{date(s.last_benchmark)}</td></tr>
                ))}
                <tr><th scope="row">Equities without a sector</th><td className={`n ${o.unclassified_equities ? "neg" : ""}`}>{plain(o.unclassified_equities, 0)}</td></tr>
              </tbody>
            </table>
          </Panel>
          <Panel flush className="s12" title="Recent runs" sub="Newest first">
            {o.runs.length === 0 ? <div className="empty">No runs recorded yet.</div> : (
              <div className="scroll-x">
                <table className="t" style={{ minWidth: 820 }}>
                  <thead><tr><th scope="col">Run</th><th scope="col" className="l">Started</th><th scope="col" className="l">Took</th><th scope="col" className="l">Result</th><th scope="col" className="l">Detail</th></tr></thead>
                  <tbody>
                    {o.runs.map((r) => {
                      const took = r.finished_at ? Math.max(0, Math.round((Date.parse(r.finished_at) - Date.parse(r.started_at)) / 1000)) : null;
                      return (
                        <tr key={r.id}>
                          <th scope="row">{KIND[r.kind] ?? r.kind}</th>
                          <td className="l n">{dateTime(r.started_at)}</td>
                          <td className="l n">{took == null ? "running" : took < 90 ? `${took} s` : `${Math.round(took / 60)} min`}</td>
                          <td className="l"><span className={`tag ${STATUS[r.status]?.[1] ?? "tag-neutral"}`}>{STATUS[r.status]?.[0] ?? r.status}</span></td>
                          <td className="l small" style={{ whiteSpace: "normal" }}>{r.error ? <span className="neg">{r.error}</span> : describe(r.detail)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>
        </div>
      </main>
    </>
  );
}
