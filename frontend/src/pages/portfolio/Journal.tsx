import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { post } from "../../api/client";
import { useDecisionQuality, useJournal } from "../../api/hooks";
import type { JournalEntry } from "../../api/types";
import { ErrorBox, Loading, Panel, Seg, Info } from "../../components/ui";
import { AiSummary } from "../../components/AiSummary";
import { DECISION_LABEL, ReviewTag } from "../Compliance";
import { HORIZON_LABEL, dateTime, pct, pp, ratio, tone } from "../../lib/format";

const PAGE = 20;
const OUTCOME: Record<string, string> = {
  played_out: "Played out",
  partly: "Partly played out",
  did_not: "Did not play out",
  too_early: "Too early to tell",
};
const STATUS: Record<string, { label: string; cls: string }> = {
  filled: { label: "Filled", cls: "tag-good" },
  partially_filled: { label: "Part filled", cls: "tag-warn" },
  open: { label: "Open", cls: "tag-neutral" },
  cancelled: { label: "Cancelled", cls: "tag-neutral" },
  expired: { label: "Expired", cls: "tag-neutral" },
  rejected: { label: "Rejected", cls: "tag-bad" },
};

function Conviction({ n }: { n: number }) {
  return (
    <span title={`Conviction ${n} of 5`} style={{ display: "inline-flex", gap: 3, alignItems: "center" }}>
      {[1, 2, 3, 4, 5].map((i) => (
        <span key={i} aria-hidden="true" style={{ width: 8, height: 8, borderRadius: 2, background: i <= n ? "var(--accent)" : "var(--line)" }} />
      ))}
      <span className="sr-only">Conviction {n} of 5</span>
    </span>
  );
}

function NoteForm({ pid, entry, onDone }: { pid: string; entry: JournalEntry; onDone: () => void }) {
  const qc = useQueryClient();
  const [text, setText] = useState("");
  const [outcome, setOutcome] = useState("");
  const m = useMutation({
    mutationFn: () => post(`/portfolios/${pid}/journal/${entry.id}/notes`, { text: text.trim(), outcome: outcome || null }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["p", pid, "journal"] });
      void qc.invalidateQueries({ queryKey: ["p", pid, "dq"] });
      onDone();
    },
  });
  const short = text.trim().length < 10;
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (!short) m.mutate();
      }}
      style={{ marginTop: 12, padding: 12, background: "var(--panel-2)", borderRadius: 8 }}
    >
      <label className="label" htmlFor={`note-${entry.id}`}>Follow-up note</label>
      <textarea id={`note-${entry.id}`} className="field" rows={3} maxLength={4000} value={text} onChange={(e) => setText(e.target.value)} placeholder="What has happened since, and what you now think." />
      <div style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "flex-end", marginTop: 10 }}>
        <label className="label" style={{ minWidth: 220 }}>
          Did the thesis play out?
          <select className="field" value={outcome} onChange={(e) => setOutcome(e.target.value)}>
            <option value="">No verdict yet</option>
            {Object.entries(OUTCOME).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        <button type="submit" className="btn btn-primary" disabled={short || m.isPending}>{m.isPending ? "Saving" : "Add note"}</button>
        <button type="button" className="btn" onClick={onDone}>Cancel</button>
      </div>
      <div className="hint">Notes are permanent and time-stamped. They cannot be edited or deleted.</div>
      {m.error && <ErrorBox error={m.error} />}
    </form>
  );
}

function Entry({ pid, e, owner }: { pid: string; e: JournalEntry; owner: boolean }) {
  const [adding, setAdding] = useState(false);
  const st = e.order_status ? STATUS[e.order_status] ?? { label: e.order_status, cls: "tag-neutral" } : null;
  return (
    <article style={{ padding: "16px", borderTop: "1px solid var(--line-soft)" }}>
      <div style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "baseline", justifyContent: "space-between" }}>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "center" }}>
          <span aria-hidden="true" style={{ width: 4, alignSelf: "stretch", borderRadius: 2, background: e.side === "buy" ? "var(--good)" : "var(--bad)" }} />
          <h3 style={{ margin: 0, fontSize: 15 }}>{e.summary}</h3>
          {st && <span className={`tag ${st.cls}`}>{st.label}</span>}
          {e.override_reason && <span className="tag tag-warn">House limit overridden</span>}
          {e.override_reason && <ReviewTag brief={e.compliance} />}
        </div>
        <span className="small muted n">#{e.seq}, {dateTime(e.created_at)}</span>
      </div>
      <p style={{ margin: "10px 0 0", lineHeight: 1.55, maxWidth: 900 }}>{e.thesis}</p>
      <dl className="facts">
        <div><dt className="muted small">Conviction</dt><dd style={{ margin: "4px 0 0" }}><Conviction n={e.conviction} /></dd></div>
        <div><dt className="muted small">Horizon</dt><dd style={{ margin: "4px 0 0" }}>{HORIZON_LABEL[e.horizon] ?? e.horizon}</dd></div>
        <div><dt className="muted small">Would prove me wrong</dt><dd style={{ margin: "4px 0 0" }}>{e.exit_trigger}</dd></div>
        <div>
          <dt className="muted small">Since the decision</dt>
          <dd style={{ margin: "4px 0 0" }}>
            {e.since_entry ? (
              <>
                <span className={tone(e.since_entry.excess)} style={{ fontWeight: 600 }}>{pp(e.since_entry.excess, 1)}</span>
                <span className="muted"> against the index</span>
                <div className="muted small" style={{ fontVariantNumeric: "tabular-nums" }}>stock {pct(e.since_entry.instrument, 1, true)}, index {pct(e.since_entry.benchmark, 1, true)}</div>
              </>
            ) : (
              <span className="muted">Not scored yet</span>
            )}
          </dd>
        </div>
      </dl>
      {e.override_reason && (
        <div className="note note-warn" style={{ marginTop: 12 }}>
          <b>Override reason.</b> {e.override_reason}
          {e.compliance && e.compliance.decision !== "pending" && (
            <div style={{ marginTop: 6 }}><b>Compliance, {DECISION_LABEL[e.compliance.decision].toLowerCase()}.</b> {e.compliance.comment}</div>
          )}
          {e.compliance?.decision === "pending" && <div style={{ marginTop: 6 }}>Compliance decision pending.</div>}
        </div>
      )}
      {e.notes.length > 0 && (
        <ol style={{ listStyle: "none", margin: "12px 0 0", padding: "0 0 0 14px", borderLeft: "2px solid var(--line)" }}>
          {e.notes.map((n) => (
            <li key={n.id} style={{ margin: "0 0 8px" }}>
              <div className="small muted">{dateTime(n.created_at)}{n.outcome ? `, ${OUTCOME[n.outcome] ?? n.outcome}` : ""}</div>
              <div style={{ marginTop: 2 }}>{n.text}</div>
            </li>
          ))}
        </ol>
      )}
      <div style={{ display: "flex", gap: 12, alignItems: "center", marginTop: 10 }}>
        <span className="small muted" title={e.hash} style={{ fontFamily: "ui-monospace, monospace" }}>Sealed {e.hash.slice(0, 12)}…</span>
        {owner && !adding && <button type="button" className="linkbtn" style={{ color: "var(--accent)" }} onClick={() => setAdding(true)}>Add note</button>}
      </div>
      {adding && <NoteForm pid={pid} entry={e} onDone={() => setAdding(false)} />}
    </article>
  );
}

function Quality({ pid }: { pid: string }) {
  const q = useDecisionQuality(pid);
  if (q.isLoading) return <Loading rows={1} />;
  if (q.error || !q.data) return <ErrorBox error={q.error} />;
  const d = q.data;
  const levels = ["1", "2", "3", "4", "5"];
  return (
    <Panel title="Decision quality" info="Each decision against the benchmark from the day it was made to today, or to its exit.">
      <div style={{ display: "grid", gridTemplateColumns: "repeat(3,1fr)", gap: 12, marginTop: 14 }}>
        <div><div className="kpi-label">Decisions</div><div className="kpi-value n">{d.decisions}</div></div>
        <div><div className="kpi-label">Scored</div><div className="kpi-value n">{d.scored}</div></div>
        <div><div className="kpi-label">Overrides</div><div className="kpi-value n">{d.overrides}</div></div>
      </div>
      <table className="t" style={{ marginTop: 14 }}>
        <thead><tr><th scope="col">Conviction</th><th scope="col">Decisions</th><th scope="col">Hit rate</th><th scope="col">Avg excess</th></tr></thead>
        <tbody>
          {levels.map((l) => {
            const r = d.by_conviction[l];
            return (
              <tr key={l}>
                <th scope="row"><Conviction n={Number(l)} /></th>
                <td className="n">{r?.decisions ?? 0}</td>
                <td className="n">{r ? pct(r.hit_rate, 0) : "—"}</td>
                <td className={`n ${r ? tone(r.avg_excess) : ""}`}>{r ? pp(r.avg_excess, 1) : "—"}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <div className="small muted" style={{ marginTop: 10 }}>
        Conviction vs outcome <b className="n">{ratio(d.conviction_correlation)}</b> <Info text="Correlation between conviction and outcome. Above zero means higher-conviction calls have done better." />
      </div>
    </Panel>
  );
}

export function JournalTab({ pid, owner, who }: { pid: string; owner: boolean; who?: string }) {
  const [page, setPage] = useState(0);
  const [side, setSide] = useState<"all" | "buy" | "sell">("all");
  const q = useJournal(pid, PAGE, page * PAGE);
  const entries = (q.data?.entries ?? []).filter((e) => side === "all" || e.side === side);
  const total = q.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE));
  return (
    <div className="grid">
      <div className="s8" style={{ display: "grid", gap: 16, alignContent: "start" }}>
        <AiSummary pid={pid} who={who ?? "this manager"} mine={owner} />
        <Panel
          flush
          title="Entries"
          info="Every order carries the reasoning behind it, written before the trade. Entries are hash-chained and cannot be changed."
          right={<Seg label="Side" value={side} onChange={setSide} options={[{ value: "all", label: "All" }, { value: "buy", label: "Buys" }, { value: "sell", label: "Sells" }]} />}
        >
          {q.isLoading ? (
            <div style={{ padding: 16 }}><Loading rows={1} /></div>
          ) : q.error ? (
            <div style={{ padding: 16 }}><ErrorBox error={q.error} /></div>
          ) : entries.length === 0 ? (
            <div className="empty">No decisions on this page{side !== "all" ? " for this side" : ""}.</div>
          ) : (
            entries.map((e) => <Entry key={e.id} pid={pid} e={e} owner={owner} />)
          )}
          {total > PAGE && (
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "12px 16px", borderTop: "1px solid var(--line)" }}>
              <span className="small muted n">Page {page + 1} of {pages}, {total} entries, newest first</span>
              <span style={{ display: "flex", gap: 8 }}>
                <button type="button" className="btn" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>Newer</button>
                <button type="button" className="btn" disabled={page + 1 >= pages} onClick={() => setPage((p) => p + 1)}>Older</button>
              </span>
            </div>
          )}
        </Panel>
      </div>
      <div className="s4" style={{ display: "grid", gap: 16, alignContent: "start" }}>
        <Quality pid={pid} />
      </div>
    </div>
  );
}
