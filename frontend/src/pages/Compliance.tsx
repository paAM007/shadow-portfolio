import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { post } from "../api/client";
import { useCompliance, useMe } from "../api/hooks";
import type { ComplianceItem, Decision, ReviewBrief } from "../api/types";
import { Welcome } from "../components/Welcome";
import { ErrorBox, Kpi, Loading, Meta, Panel, Seg, MinLength } from "../components/ui";
import { date, dateTime, pct } from "../lib/format";

export const DECISION_LABEL: Record<Decision | "pending", string> = {
  pending: "Pending",
  accepted: "Accepted",
  action_required: "Action required",
  escalated: "Escalated",
};
const DECISION_TAG: Record<Decision | "pending", string> = {
  pending: "tag-neutral",
  accepted: "tag-good",
  action_required: "tag-warn",
  escalated: "tag-bad",
};

/** The compliance status of an override or a breach, as a small tag with the reviewer's comment on hover. */
export function ReviewTag({ brief }: { brief: ReviewBrief | null | undefined }) {
  if (!brief) return null;
  const title = brief.comment ? `${brief.reviewer ?? "Compliance"}, ${brief.at ? dateTime(brief.at) : ""}: ${brief.comment}` : undefined;
  return <span className={`tag ${DECISION_TAG[brief.decision]}`} title={title}>{DECISION_LABEL[brief.decision]}</span>;
}

type Show = "pending" | "followup" | "all";
type Kind = "all" | "override" | "breach";
const MIN_COMMENT = 10;

function Decide({ item, onDone }: { item: ComplianceItem; onDone: (decision: Decision) => void }) {
  const [decision, setDecision] = useState<Decision | null>(null);
  const [comment, setComment] = useState("");
  const qc = useQueryClient();
  const m = useMutation({
    mutationFn: () => post<{ id: number }>("/compliance/reviews", { kind: item.kind, subject_id: item.id, decision, comment: comment.trim() }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["c"] });
      void qc.invalidateQueries({ queryKey: ["p"] });
      if (decision) onDone(decision);
    },
  });
  const ok = decision !== null && comment.trim().length >= MIN_COMMENT;
  const id = `c-${item.kind}-${item.id}`;
  return (
    <form
      className="decide"
      onSubmit={(e) => {
        e.preventDefault();
        if (ok) m.mutate();
      }}
    >
      <div className="label" id={`${id}-d`}>{item.review ? "Record a new decision" : "Decision"}</div>
      <div className="seg" role="group" aria-labelledby={`${id}-d`} style={{ marginTop: 6 }}>
        {(["accepted", "action_required", "escalated"] as Decision[]).map((d) => (
          <button key={d} type="button" aria-pressed={decision === d} onClick={() => setDecision(d)}>{DECISION_LABEL[d]}</button>
        ))}
      </div>
      <label className="label" style={{ display: "block", marginTop: 10 }} htmlFor={`${id}-c`}>
        Reason<MinLength text={comment} min={MIN_COMMENT} />
      </label>
      <textarea id={`${id}-c`} className="field" rows={2} maxLength={2000} value={comment} onChange={(e) => setComment(e.target.value)}
        placeholder={decision === "accepted" ? "Why the rationale holds, and anything to watch" : decision === "action_required" ? "What the fund manager must do, and by when" : decision === "escalated" ? "Who it goes to, and why" : "Choose a decision, then give the reason"} />
      {m.error ? <ErrorBox error={m.error} /> : null}
      <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
        <button type="submit" className="btn btn-primary" disabled={!ok || m.isPending}>{m.isPending ? "Recording" : "Record decision"}</button>
        <span className="hint" style={{ alignSelf: "center" }}>Signed with your name and sealed in the audit trail.</span>
      </div>
    </form>
  );
}

function Item({ item, canDecide, onDecided }: { item: ComplianceItem; canDecide: boolean; onDecided: (msg: string) => void }) {
  const [open, setOpen] = useState(false);
  const r = item.review;
  const brief: ReviewBrief = r ? { decision: r.decision, comment: r.comment, reviewer: r.reviewer, at: r.at } : { decision: "pending" };
  return (
    <li className="item">
      <div className="item-head">
        <div style={{ minWidth: 0 }}>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
            <span className={`tag ${item.kind === "override" ? "tag-warn" : item.severity === "hard" ? "tag-bad" : "tag-warn"}`}>
              {item.kind === "override" ? "Override" : item.severity === "hard" ? "SEBI breach" : "House breach"}
            </span>
            <ReviewTag brief={brief} />
            {item.overdue && <span className="tag tag-bad">Past cure date</span>}
            {item.waiting_days != null && item.waiting_days > 0 && (
              <span className={`tag ${item.late ? "tag-bad" : "tag-neutral"}`}>{item.waiting_days}d waiting{item.late ? ", late" : ""}</span>
            )}
            {item.kind === "breach" && !item.open && <span className="tag tag-neutral">Cured {date(item.closed_on)}</span>}
          </div>
          <div style={{ fontWeight: 600, marginTop: 6 }}>{item.title}</div>
          <div className="small muted" style={{ marginTop: 2 }}>
            <Link to={`/p/${item.portfolio_id}/overview`}>{item.code}</Link>{item.participant ? `, ${item.participant}` : ""}, {item.kind === "override" ? "placed" : "opened"} {date(item.on)}
            {item.kind === "breach" ? `, cure by ${date(item.cure_by)}` : item.order_status ? `, order ${item.order_status.replace(/_/g, " ")}` : ""}
          </div>
        </div>
        <button type="button" className="btn" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Close" : canDecide ? (r ? "Review again" : "Review") : "Details"}</button>
      </div>
      {open && (
        <div className="item-body">
          {item.kind === "override" ? (
            <>
              <div className="label">Manager's reason</div>
              <blockquote>{item.detail}</blockquote>
              {item.thesis && <><div className="label">Thesis</div><blockquote>{item.thesis}</blockquote></>}
              {item.rules && item.rules.length > 0 && (
                <table className="t" style={{ marginTop: 8 }}>
                  <thead><tr><th scope="col">Limit</th><th scope="col">Cap</th><th scope="col">Before</th><th scope="col">After</th></tr></thead>
                  <tbody>
                    {item.rules.map((x, i) => (
                      <tr key={i}><th scope="row">{x.name}{x.subject ? <span className="muted">, {x.subject}</span> : null}</th><td className="n">{x.direction === "min" ? "at least " : "at most "}{pct(x.limit, 2)}</td><td className="n">{pct(x.before, 2)}</td><td className="n">{pct(x.after, 2)}</td></tr>
                    ))}
                  </tbody>
                </table>
              )}
            </>
          ) : (
            <div className="small">
              <b>{item.detail}</b>: worst {pct(item.worst_value, 2)} against a limit of {pct(item.limit, 2)}.{" "}
              {item.open ? (item.overdue ? "Still open past its cure date." : `Open; must be cured by ${date(item.cure_by)}.`) : `Cured on ${date(item.closed_on)}.`}
            </div>
          )}
          {r && (
            <div style={{ marginTop: 12 }}>
              <div className="label">History</div>
              <ol className="history">
                {r.history.map((h) => (
                  <li key={h.id}><ReviewTag brief={{ decision: h.decision }} /> <span className="small muted">{h.reviewer}, {dateTime(h.at)}</span><div className="small">{h.comment}</div></li>
                ))}
              </ol>
            </div>
          )}
          {canDecide && <Decide item={item} onDone={(d) => { setOpen(false); onDecided(`${DECISION_LABEL[d]}: ${item.title}, ${item.code}. Recorded and sealed in the audit trail.`); }} />}
        </div>
      )}
    </li>
  );
}

export function CompliancePage() {
  const { cid = "" } = useParams();
  const q = useCompliance(cid);
  const me = useMe();
  const canDecide = !!me.data?.roles.includes("compliance");
  const [show, setShow] = useState<Show>("pending");
  const [kind, setKind] = useState<Kind>("all");
  const [recorded, setRecorded] = useState<string | null>(null);
  const cohort = me.data?.cohorts.find((c) => c.id === cid);

  const items = useMemo(() => (q.data?.items ?? []).filter((i) => {
    if (kind !== "all" && i.kind !== kind) return false;
    if (show === "pending") return !i.review;
    if (show === "followup") return i.overdue || i.late || (!!i.review && i.review.decision !== "accepted");
    return true;
  // late first, then the longest waiting, then the newest
  }).sort((a, b) => Number(b.late) - Number(a.late) || (b.waiting_days ?? -1) - (a.waiting_days ?? -1) || b.on.localeCompare(a.on)), [q.data, show, kind]);

  if (q.isLoading) return <div className="page"><Loading /></div>;
  if (q.error || !q.data) return <div className="page"><ErrorBox error={q.error} /></div>;
  const c = q.data.counts;
  return (
    <>
      <section className="head">
        <div className="head-in">
          <p className="context">Compliance{cohort ? `, ${cohort.name}` : ""}</p>
          <h1 className="verdict">
            {c.pending === 0
              ? "Nothing is waiting for a decision."
              : `${c.pending} ${c.pending === 1 ? "decision is" : "decisions are"} waiting${c.late ? `, ${c.late} past the ${q.data.sla_days}-day deadline` : ""}.`}
          </h1>
          <Meta items={[`Results to ${date(q.data.as_of)}`, `decisions are due within ${q.data.sla_days} days`]} />
          <div className="kpis" style={{ paddingBottom: 18 }}>
            <Kpi label="Waiting" value={c.pending} sub={`${c.pending_overrides} override${c.pending_overrides === 1 ? "" : "s"}, ${c.pending_breaches} breach${c.pending_breaches === 1 ? "" : "es"}`} info="Every house-limit override and every limit breach needs a recorded decision." />
            <Kpi accent={c.late ? "bad" : "good"} label="Late" value={c.late} subClass={c.late ? "neg" : "pos"} sub={`over ${q.data.sla_days} days`} />
            <Kpi accent={c.action_required ? "warn" : undefined} label="Action required" value={c.action_required} sub="with the manager" />
            <Kpi accent={c.escalated ? "bad" : undefined} label="Escalated" value={c.escalated} sub="to the CIO or risk" />
            <Kpi accent={c.overdue_breaches ? "bad" : "good"} label="Overdue breaches" value={c.overdue_breaches} subClass={c.overdue_breaches ? "neg" : "pos"} sub="past cure date" />
            <Kpi label="Total items" value={c.total} />
          </div>
        </div>
      </section>
      <main className="page">
        {canDecide && <Welcome kind="compliance" />}
        {!canDecide && <div className="note note-info" style={{ marginTop: 0, marginBottom: 16 }}>Read only: only the compliance team can record them.</div>}
        {recorded && (
          <div className="note note-good" role="status" style={{ marginTop: 0, marginBottom: 16, display: "flex", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
            <span>{recorded}</span>
            <button type="button" className="linkbtn" onClick={() => setRecorded(null)}>Dismiss</button>
          </div>
        )}
        <Panel
          flush
          title="Queue"
          right={
            <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
              <Seg<Show> label="Show" value={show} onChange={setShow} options={[{ value: "pending", label: `Pending (${c.pending})` }, { value: "followup", label: "Needs follow-up" }, { value: "all", label: "All" }]} />
              <Seg<Kind> label="Kind" value={kind} onChange={setKind} options={[{ value: "all", label: "Both" }, { value: "override", label: "Overrides" }, { value: "breach", label: "Breaches" }]} />
            </div>
          }
        >
          {items.length === 0 ? (
            <div className="empty">{show === "pending" ? "Nothing is waiting for a decision." : "Nothing to show."}</div>
          ) : (
            <ul className="items">{items.map((i) => <Item key={`${i.kind}-${i.id}`} item={i} canDecide={canDecide} onDecided={setRecorded} />)}</ul>
          )}
        </Panel>
      </main>
    </>
  );
}
