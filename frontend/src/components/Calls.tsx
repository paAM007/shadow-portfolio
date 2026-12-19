import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { post } from "../api/client";
import type { CallKind, ManagerCall } from "../api/types";
import { date, dateTime } from "../lib/format";
import { ErrorBox, MinLength } from "./ui";

export const CALL: Record<CallKind, { label: string; cls: string; hint: string }> = {
  hire: { label: "Hire", cls: "tag-good", hint: "Offer them the fund" },
  shortlist: { label: "Shortlist", cls: "tag-good", hint: "A strong candidate; decide at the end" },
  watch: { label: "Watch", cls: "tag-neutral", hint: "Promising, too early to judge" },
  not_now: { label: "Not now", cls: "tag-warn", hint: "Not for this fund at present" },
};
const ORDER: CallKind[] = ["hire", "shortlist", "watch", "not_now"];
const MIN = 10;

export function CallTag({ c, empty = "None yet" }: { c: ManagerCall | undefined; empty?: string }) {
  if (!c) return <span className="muted">{empty}</span>;
  return (
    <span className={`tag ${CALL[c.call].cls}`} title={`${c.by === "you" ? "You" : c.by ?? "Leadership"}, ${dateTime(c.created_at)}: ${c.reason}`}>
      {CALL[c.call].label}
    </span>
  );
}

/** Leadership's call on one manager: the one that stands, the ones before it, and a form for a new one. */
export function CallBox({ cid, pid, who, history }: { cid: string; pid: string; who: string; history: ManagerCall[] }) {
  const [call, setCall] = useState<CallKind | null>(null);
  const [reason, setReason] = useState("");
  const [open, setOpen] = useState(false);
  const qc = useQueryClient();
  const m = useMutation({
    mutationFn: () => post<ManagerCall>(`/cohorts/${cid}/calls`, { portfolio_id: pid, call, reason: reason.trim() }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["c", cid, "calls"] });
      setCall(null);
      setReason("");
      setOpen(false);
    },
  });
  const now = history[0];
  const ok = call !== null && reason.trim().length >= MIN;
  const id = `call-${pid}`;
  return (
    <div className="callbox">
      <div className="callbox-head">
        <div style={{ minWidth: 0 }}>
          <h3>Leadership's call on {who}</h3>
          {now ? (
            <p className="small muted" style={{ margin: 0 }}>
              <CallTag c={now} /> {now.by === "you" ? "Your call" : `${now.by ?? "Leadership"}'s call`}, {dateTime(now.created_at)}, on results to {date(now.as_of)}.
            </p>
          ) : (
            <p className="small muted" style={{ margin: 0 }}>No call yet. Record where {who} stands, so the board sees leadership's view next to the numbers.</p>
          )}
        </div>
        {!open && <button type="button" className="btn" onClick={() => setOpen(true)}>{now ? "Record a new call" : "Record a call"}</button>}
      </div>
      {now && <blockquote className="callbox-reason">{now.reason}</blockquote>}
      {open && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (ok) m.mutate();
          }}
          style={{ marginTop: 12 }}
        >
          <div className="label" id={`${id}-k`}>Call</div>
          <div className="seg" role="group" aria-labelledby={`${id}-k`} style={{ marginTop: 6 }}>
            {ORDER.map((k) => (
              <button key={k} type="button" title={CALL[k].hint} aria-pressed={call === k} onClick={() => setCall(k)}>{CALL[k].label}</button>
            ))}
          </div>
          <label className="label" style={{ display: "block", marginTop: 10 }} htmlFor={`${id}-r`}>
            Reason<MinLength text={reason} min={MIN} />
          </label>
          <textarea id={`${id}-r`} className="field" rows={2} maxLength={2000} value={reason} onChange={(e) => setReason(e.target.value)}
            placeholder={call ? `Why ${CALL[call].label.toLowerCase()}: the evidence you weighed` : "Choose a call, then give the reason"} />
          {m.error ? <ErrorBox error={m.error} /> : null}
          <div style={{ display: "flex", gap: 8, marginTop: 10, flexWrap: "wrap" }}>
            <button type="submit" className="btn btn-primary" disabled={!ok || m.isPending}>{m.isPending ? "Recording" : "Record call"}</button>
            <button type="button" className="btn" onClick={() => setOpen(false)}>Cancel</button>
            <span className="hint" style={{ alignSelf: "center" }}>Leadership only: {who} never sees it. Signed with your name and sealed in the audit trail.</span>
          </div>
        </form>
      )}
      {history.length > 1 && (
        <details className="callbox-hist">
          <summary className="small">Earlier calls ({history.length - 1})</summary>
          <ul>
            {history.slice(1).map((h) => (
              <li key={h.id} className="small"><CallTag c={h} /> {h.by === "you" ? "You" : h.by}, {dateTime(h.created_at)}: {h.reason}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
