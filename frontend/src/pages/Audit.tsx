import { useQuery } from "@tanstack/react-query";
import { Fragment, useState, type FormEvent } from "react";
import { api, download } from "../api/client";
import { useAudit, useAuditActions, type AuditFilter } from "../api/hooks";
import { ErrorBox, Loading, Panel } from "../components/ui";
import { dateTime, plain } from "../lib/format";

interface VerifyOut { ok: boolean; checked: number; first_bad_seq: number | null; reason: string | null }

/** Plain-English names for the recorded actions; anything new still shows its code. */
export const ACTION_LABEL: Record<string, string> = {
  "order.placed": "Order placed",
  "order.cancelled": "Order cancelled",
  "journal.note_added": "Journal note added",
  "portfolio.day_closed": "Day closed",
  "market.loaded": "Market data loaded",
  "instruments.loaded": "Instruments loaded",
  "calendar.holiday": "Holiday added",
  "cohort.created": "Programme created",
  "cohort.updated": "Programme changed",
  "cohort.participant_added": "Participant added",
  "cohort.started": "Programme started",
  "user.created": "User created",
  "user.signed_in": "Signed in",
  "role.granted": "Role granted",
  "role.revoked": "Role revoked",
  "compliance.reviewed": "Compliance review",
  "audit.exported": "Audit trail exported",
  "results.exported": "Results exported",
};
const label = (a: string) => ACTION_LABEL[a] ?? a;

const EMPTY: AuditFilter = { action: "", actor: "", portfolio: "", since: "", until: "" };

export function AuditPage() {
  const [stack, setStack] = useState<number[]>([]);
  const [draft, setDraft] = useState<AuditFilter>(EMPTY);
  const [filter, setFilter] = useState<AuditFilter>(EMPTY);
  const [open, setOpen] = useState<number | null>(null);
  const [dlErr, setDlErr] = useState<unknown>(null);
  const before = stack[stack.length - 1];
  const q = useAudit(before, filter);
  const actions = useAuditActions();
  const v = useQuery({ queryKey: ["audit", "verify"], queryFn: () => api<VerifyOut>("/audit/verify"), staleTime: 60_000 });
  const filtered = Object.values(filter).some(Boolean);

  const apply = (f: AuditFilter) => {
    setFilter(f);
    setStack([]);
    setOpen(null);
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    apply(draft);
  };
  const set = (k: keyof AuditFilter) => (e: { target: { value: string } }) => setDraft((d) => ({ ...d, [k]: e.target.value }));

  return (
    <>
      <section className="head">
        <div className="head-in">
          <div className="head-row">
            <div>
              <h1>Audit trail</h1>
              <div className="muted" style={{ marginTop: 4, fontSize: 13 }}>
                Every sign-in, order, journal note, compliance decision, daily close, data load, export and admin change. Hash-chained and append-only: who, what and when are sealed with each record.
              </div>
            </div>
            <div className="no-print" style={{ display: "flex", gap: 8 }}>
              <button type="button" className="btn" onClick={() => void v.refetch()} disabled={v.isFetching}>{v.isFetching ? "Verifying" : "Verify again"}</button>
              <button type="button" className="btn btn-primary" onClick={() => { setDlErr(null); download("/audit/export.jsonl", "audit-chain.jsonl").catch(setDlErr); }}>Export chain</button>
            </div>
          </div>
        </div>
      </section>
      <main className="page">
        <div className="grid">
          <div className="s12">
            {v.error ? <ErrorBox error={v.error} /> : v.data ? (
              v.data.ok ? (
                <div className="note note-good" role="status" style={{ marginTop: 0 }}>
                  <b>The chain is intact.</b> {plain(v.data.checked, 0)} events checked: each record matches its hash, links to the one before, and says the same who, what and when it was sealed with.
                </div>
              ) : (
                <div className="note note-bad" role="alert" style={{ marginTop: 0 }}>
                  <b>The chain is broken at event {v.data.first_bad_seq}.</b> {v.data.reason} Treat everything from this event on as untrusted and escalate to the CISO and the compliance officer.
                </div>
              )
            ) : null}
            {dlErr ? <ErrorBox error={dlErr} /> : null}
          </div>
          <Panel flush className="s12" title="Events" sub="Newest first. Select an event to see its full sealed record.">
            <form className="filters" onSubmit={submit} aria-label="Filter events">
              <label className="label">Person
                <input className="field" value={draft.actor} onChange={set("actor")} placeholder="Name or sign-in id" />
              </label>
              <label className="label">Portfolio
                <input className="field" value={draft.portfolio} onChange={set("portfolio")} placeholder="P-02" style={{ width: 110 }} />
              </label>
              <label className="label">Action
                <select className="field" value={draft.action} onChange={set("action")}>
                  <option value="">All actions</option>
                  {(actions.data ?? []).map((a) => <option key={a} value={a}>{label(a)}</option>)}
                </select>
              </label>
              <label className="label">From
                <input className="field" type="date" value={draft.since} onChange={set("since")} />
              </label>
              <label className="label">To
                <input className="field" type="date" value={draft.until} onChange={set("until")} />
              </label>
              <div style={{ display: "flex", gap: 8, alignSelf: "flex-end" }}>
                <button type="submit" className="btn btn-primary">Apply</button>
                {filtered && <button type="button" className="btn" onClick={() => { setDraft(EMPTY); apply(EMPTY); }}>Clear</button>}
              </div>
            </form>
            {q.isLoading ? <div style={{ padding: 16 }}><Loading rows={1} /></div> : q.error || !q.data ? <div style={{ padding: 16 }}><ErrorBox error={q.error} /></div> : q.data.events.length === 0 ? (
              <div className="empty">No events match{filtered ? " these filters" : ""}.</div>
            ) : (
              <div className="scroll-x">
                <table className="t" style={{ minWidth: 980 }}>
                  <thead>
                    <tr>
                      <th scope="col">#</th>
                      <th scope="col" className="l">When (IST)</th>
                      <th scope="col" className="l">Who</th>
                      <th scope="col" className="l">What</th>
                      <th scope="col" className="l">Portfolio</th>
                      <th scope="col" className="l">Record</th>
                      <th scope="col" className="l">From</th>
                      <th scope="col">Hash</th>
                    </tr>
                  </thead>
                  <tbody>
                    {q.data.events.map((e) => (
                      <Fragment key={e.seq}>
                        <tr className={open === e.seq ? "sel" : undefined}>
                          <th scope="row" className="n">
                            <button type="button" className="sortbtn" aria-expanded={open === e.seq} onClick={() => setOpen(open === e.seq ? null : e.seq)}>
                              <span aria-hidden="true">{open === e.seq ? "▾" : "▸"}</span> {e.seq}
                            </button>
                          </th>
                          <td className="l n">{dateTime(e.at)}</td>
                          <td className="l">{e.actor_name ?? <span className="muted">{e.actor.startsWith("system") ? "Daily batch (system)" : e.actor}</span>}</td>
                          <td className="l">{label(e.action)}</td>
                          <td className="l">{e.portfolio_code ?? <span className="muted">—</span>}</td>
                          <td className="l muted" style={{ maxWidth: 240, overflow: "hidden", textOverflow: "ellipsis" }} title={`${e.entity} ${e.entity_id}`}>{e.entity} {e.entity_id}</td>
                          <td className="l muted">{e.ip ?? "—"}</td>
                          <td className="n mono">{e.hash.slice(0, 12)}…</td>
                        </tr>
                        {open === e.seq && (
                          <tr>
                            <td colSpan={8} style={{ background: "var(--panel-2)", textAlign: "left", whiteSpace: "normal" }}>
                              <div className="small muted mono" style={{ wordBreak: "break-all" }}>
                                action {e.action} · actor {e.actor}<br />hash {e.hash}<br />prev {e.prev_hash}
                              </div>
                              <pre style={{ margin: "8px 0 0", fontSize: 12, whiteSpace: "pre-wrap", wordBreak: "break-word" }}>{JSON.stringify(e.payload, null, 2)}</pre>
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <div className="pager">
              <button type="button" className="btn" disabled={stack.length === 0} onClick={() => { setStack((s) => s.slice(0, -1)); setOpen(null); }}>Newer</button>
              <button type="button" className="btn" disabled={!q.data?.next_before_seq} onClick={() => { const n = q.data?.next_before_seq; if (n) { setStack((s) => [...s, n]); setOpen(null); } }}>Older</button>
            </div>
          </Panel>
          <div className="s12 small muted">
            To check the export independently: for each line, sha256(prev_hash + "|" + seq + "|" + payload_text) must equal hash, starting from 64 zeros. Each payload_text is the sealed record itself (who, what, when, from where, and the details), so it can be compared with any other copy.
          </div>
        </div>
      </main>
    </>
  );
}
