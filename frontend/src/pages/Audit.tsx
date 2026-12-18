import { useQuery } from "@tanstack/react-query";
import { Fragment, useState } from "react";
import { api, download } from "../api/client";
import { useAudit } from "../api/hooks";
import { ErrorBox, Loading, Panel } from "../components/ui";
import { dateTime, plain } from "../lib/format";

interface VerifyOut { ok: boolean; checked: number; first_bad_seq: number | null; reason: string | null }

const ACTIONS = [
  "", "order.placed", "order.cancelled", "journal.note_added", "portfolio.day_closed", "market.loaded", "instruments.loaded", "calendar.holiday",
  "cohort.created", "cohort.updated", "cohort.participant_added", "cohort.started", "user.created", "role.granted", "role.revoked",
];

export function AuditPage() {
  const [stack, setStack] = useState<number[]>([]);
  const [action, setAction] = useState("");
  const [open, setOpen] = useState<number | null>(null);
  const [dlErr, setDlErr] = useState<unknown>(null);
  const before = stack[stack.length - 1];
  const q = useAudit(before, action || undefined);
  const v = useQuery({ queryKey: ["audit", "verify"], queryFn: () => api<VerifyOut>("/audit/verify"), staleTime: 60_000 });

  return (
    <>
      <section className="head">
        <div className="head-in">
          <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", gap: 16, alignItems: "flex-start", paddingBottom: 18 }}>
            <div>
              <h1>Audit trail</h1>
              <div className="muted" style={{ marginTop: 4, fontSize: 13 }}>Every order, journal note, daily NAV close, data load and admin change, hash-chained and append-only.</div>
            </div>
            <div style={{ display: "flex", gap: 8 }}>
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
                <div className="note note-good" role="status">
                  <b>The chain is intact.</b> {plain(v.data.checked, 0)} events checked: each hash matches its content and links to the one before.
                </div>
              ) : (
                <div className="note note-bad" role="alert">
                  <b>The chain is broken at event {v.data.first_bad_seq}.</b> {v.data.reason} Treat everything from this event on as untrusted and escalate to compliance.
                </div>
              )
            ) : null}
            {dlErr ? <ErrorBox error={dlErr} /> : null}
          </div>
          <Panel
            flush
            className="s12"
            title="Events"
            sub="Newest first. Select an event to see its full record."
            right={
              <label className="label" style={{ display: "flex", gap: 8, alignItems: "center" }}>
                Action
                <select className="field" style={{ marginTop: 0, width: 200 }} value={action} onChange={(e) => { setAction(e.target.value); setStack([]); setOpen(null); }}>
                  {ACTIONS.map((a) => <option key={a} value={a}>{a || "All actions"}</option>)}
                </select>
              </label>
            }
          >
            {q.isLoading ? <div style={{ padding: 16 }}><Loading rows={1} /></div> : q.error || !q.data ? <div style={{ padding: 16 }}><ErrorBox error={q.error} /></div> : q.data.events.length === 0 ? (
              <div className="empty">No events{action ? ` for ${action}` : ""}.</div>
            ) : (
              <div className="scroll-x">
                <table className="t" style={{ minWidth: 900 }}>
                  <thead><tr><th scope="col">#</th><th scope="col" style={{ textAlign: "left" }}>When</th><th scope="col" style={{ textAlign: "left" }}>Actor</th><th scope="col" style={{ textAlign: "left" }}>Action</th><th scope="col" style={{ textAlign: "left" }}>Entity</th><th scope="col" style={{ textAlign: "left" }}>From</th><th scope="col">Hash</th></tr></thead>
                  <tbody>
                    {q.data.events.map((e) => (
                      <Fragment key={e.seq}>
                        <tr onClick={() => setOpen(open === e.seq ? null : e.seq)} style={{ cursor: "pointer" }} className={open === e.seq ? "sel" : undefined} aria-expanded={open === e.seq}>
                          <th scope="row" className="n">{e.seq}</th>
                          <td className="l n">{dateTime(e.at)}</td>
                          <td className="l">{e.actor}</td>
                          <td className="l"><code>{e.action}</code></td>
                          <td className="l" style={{ maxWidth: 280, overflow: "hidden", textOverflow: "ellipsis" }} title={`${e.entity} ${e.entity_id}`}>{e.entity} <span className="muted">{e.entity_id}</span></td>
                          <td className="l muted">{e.ip ?? "—"}</td>
                          <td className="n" style={{ fontFamily: "ui-monospace, monospace", fontSize: 12 }}>{e.hash.slice(0, 12)}…</td>
                        </tr>
                        {open === e.seq && (
                          <tr>
                            <td colSpan={7} style={{ background: "var(--panel-2)", textAlign: "left", whiteSpace: "normal" }}>
                              <div className="small muted" style={{ fontFamily: "ui-monospace, monospace", wordBreak: "break-all" }}>hash {e.hash}<br />prev {e.prev_hash}</div>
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
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, padding: "12px 16px", borderTop: "1px solid var(--line)" }}>
              <button type="button" className="btn" disabled={stack.length === 0} onClick={() => { setStack((s) => s.slice(0, -1)); setOpen(null); }}>Newer</button>
              <button type="button" className="btn" disabled={!q.data?.next_before_seq} onClick={() => { const n = q.data?.next_before_seq; if (n) { setStack((s) => [...s, n]); setOpen(null); } }}>Older</button>
            </div>
          </Panel>
          <div className="s12 small muted">
            To check the export independently: for each line, sha256(prev_hash + "|" + seq + "|" + payload_text) must equal hash, starting from 64 zeros.
          </div>
        </div>
      </main>
    </>
  );
}
