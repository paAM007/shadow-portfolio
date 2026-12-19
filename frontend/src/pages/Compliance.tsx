import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { post } from "../api/client";
import { useCompliance, useMe } from "../api/hooks";
import type { ComplianceItem, Decision, ReviewBrief } from "../api/types";
import { ErrorBox, Kpi, Loading, Panel, Seg } from "../components/ui";
import { date, dateTime, pct } from "../lib/format";

export const DECISION_LABEL: Record<Decision | "pending", string> = {
  pending: "Awaiting compliance",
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

function Decide({ item, onDone }: { item: ComplianceItem; onDone: () => void }) {
  const [decision, setDecision] = useState<Decision | null>(null);
  const [comment, setComment] = useState("");
  const qc = useQueryClient();
  const m = useMutation({
    mutationFn: () => post<{ id: number }>("/compliance/reviews", { kind: item.kind, subject_id: item.id, decision, comment: comment.trim() }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["c"] });
      void qc.invalidateQueries({ queryKey: ["p"] });
      onDone();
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
        Reason, as it should read in the record<span className="count n">{comment.trim().length} / {MIN_COMMENT} minimum</span>
      </label>
      <textarea id={`${id}-c`} className="field" rows={2} maxLength={2000} value={comment} onChange={(e) => setComment(e.target.value)}
        placeholder={decision === "accepted" ? "Why the rationale holds, and anything to watch" : decision === "action_required" ? "What the fund manager must do, and by when" : decision === "escalated" ? "Who it goes to, and why" : "Choose a decision, then give the reason"} />
      {m.error ? <ErrorBox error={m.error} /> : null}
      <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
        <button type="submit" className="btn btn-primary" disabled={!ok || m.isPending}>{m.isPending ? "Recording" : "Record decision"}</button>
        <span className="hint" style={{ alignSelf: "center" }}>Decisions are signed with your name, kept for good and added to the audit trail.</span>
      </div>
    </form>
  );
}

function Item({ item, canDecide }: { item: ComplianceItem; canDecide: boolean }) {
  const [open, setOpen] = useState(false);
  const r = item.review;
  const brief: ReviewBrief = r ? { decision: r.decision, comment: r.comment, reviewer: r.reviewer, at: r.at } : { decision: "pending" };
  return (
    <li className="item">
      <div className="item-head">
        <div style={{ minWidth: 0 }}>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
            <span className={`tag ${item.kind === "override" ? "tag-warn" : item.severity === "hard" ? "tag-bad" : "tag-warn"}`}>
              {item.kind === "override" ? "House-limit override" : item.severity === "hard" ? "SEBI limit breach" : "House limit breach"}
            </span>
            <ReviewTag brief={brief} />
            {item.overdue && <span className="tag tag-bad">Past its cure date</span>}
            {item.waiting_days != null && item.waiting_days > 0 && (
              <span className={`tag ${item.late ? "tag-bad" : "tag-neutral"}`}>Waiting {item.waiting_days} day{item.waiting_days === 1 ? "" : "s"}{item.late ? ", late" : ""}</span>
            )}
            {item.kind === "breach" && !item.open && <span className="tag tag-neutral">Cured {date(item.closed_on)}</span>}
          </div>
          <div style={{ fontWeight: 600, marginTop: 6 }}>{item.title}</div>
          <div className="small muted" style={{ marginTop: 2 }}>
            <Link to={`/p/${item.portfolio_id}/overview`}>{item.code}</Link>{item.participant ? `, ${item.participant}` : ""} · {item.kind === "override" ? "placed" : "opened"} {date(item.on)}
            {item.kind === "breach" ? ` · cure by ${date(item.cure_by)}` : item.order_status ? ` · order ${item.order_status.replace(/_/g, " ")}` : ""}
          </div>
        </div>
        <button type="button" className="btn" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Close" : canDecide ? (r ? "Review again" : "Review") : "Details"}</button>
      </div>
      {open && (
        <div className="item-body">
          {item.kind === "override" ? (
            <>
              <div className="label">The fund manager's reason for overriding</div>
              <blockquote>{item.detail}</blockquote>
              {item.thesis && <><div className="label">Thesis</div><blockquote>{item.thesis}</blockquote></>}
              {item.rules && item.rules.length > 0 && (
                <table className="t" style={{ marginTop: 8 }}>
                  <thead><tr><th scope="col">Limit overridden</th><th scope="col">Limit</th><th scope="col">Before</th><th scope="col">After</th></tr></thead>
                  <tbody>
                    {item.rules.map((x, i) => (
                      <tr key={i}><th scope="row">{x.name}{x.subject ? <span className="muted"> · {x.subject}</span> : null}</th><td className="n">{x.direction === "min" ? "at least " : "at most "}{pct(x.limit, 2)}</td><td className="n">{pct(x.before, 2)}</td><td className="n">{pct(x.after, 2)}</td></tr>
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
              <div className="label">Decisions so far</div>
              <ol className="history">
                {r.history.map((h) => (
                  <li key={h.id}><ReviewTag brief={{ decision: h.decision }} /> <span className="small muted">{h.reviewer}, {dateTime(h.at)}</span><div className="small">{h.comment}</div></li>
                ))}
              </ol>
            </div>
          )}
          {canDecide && <Decide item={item} onDone={() => setOpen(false)} />}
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
  const cohort = me.data?.cohorts.find((c) => c.id === cid);

  const items = useMemo(() => (q.data?.items ?? []).filter((i) => {
    if (kind !== "all" && i.kind !== kind) return false;
    if (show === "pending") return !i.review;
    if (show === "followup") return i.overdue || i.late || (!!i.review && i.review.decision !== "accepted");
    return true;
  }), [q.data, show, kind]);

  if (q.isLoading) return <div className="page"><Loading /></div>;
  if (q.error || !q.data) return <div className="page"><ErrorBox error={q.error} /></div>;
  const c = q.data.counts;
  return (
    <>
      <section className="head">
        <div className="head-in">
          <h1>Compliance review</h1>
          <div className="muted" style={{ marginTop: 4, fontSize: 13 }}>
            {cohort?.name ?? "Programme"}, up to {date(q.data.as_of)}. Every house-limit override and every limit breach needs a recorded decision.
          </div>
          <div className="kpis" style={{ paddingBottom: 18 }}>
            <Kpi label="Awaiting a decision" value={c.pending} sub={`${c.pending_overrides} override${c.pending_overrides === 1 ? "" : "s"}, ${c.pending_breaches} breach${c.pending_breaches === 1 ? "" : "es"}`} />
            <Kpi label={`Waiting over ${q.data.sla_days} days`} value={c.late} subClass={c.late ? "neg" : "pos"} sub={c.late ? "past the review deadline" : "all within the deadline"} />
            <Kpi label="Action required" value={c.action_required} sub="sent back to the fund manager" />
            <Kpi label="Escalated" value={c.escalated} subClass={c.escalated ? "neg" : ""} sub="to the CIO or the risk committee" />
            <Kpi label="Breaches past cure date" value={c.overdue_breaches} subClass={c.overdue_breaches ? "neg" : "pos"} sub={c.overdue_breaches ? "need follow-up" : "none"} />
            <Kpi label="Items in the programme" value={c.total} />
          </div>
        </div>
      </section>
      <main className="page">
        {!canDecide && <div className="note note-info" style={{ marginTop: 0, marginBottom: 16 }}>You can see compliance decisions; only the compliance team can record them.</div>}
        <Panel
          title="Queue"
          sub="Newest first"
          right={
            <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
              <Seg<Show> label="Show" value={show} onChange={setShow} options={[{ value: "pending", label: `Awaiting decision (${c.pending})` }, { value: "followup", label: "Needs follow-up" }, { value: "all", label: "Everything" }]} />
              <Seg<Kind> label="Kind" value={kind} onChange={setKind} options={[{ value: "all", label: "All" }, { value: "override", label: "Overrides" }, { value: "breach", label: "Breaches" }]} />
            </div>
          }
        >
          {items.length === 0 ? (
            <div className="empty">{show === "pending" ? "Nothing is waiting for a decision." : "Nothing to show."}</div>
          ) : (
            <ul className="items">{items.map((i) => <Item key={`${i.kind}-${i.id}`} item={i} canDecide={canDecide} />)}</ul>
          )}
        </Panel>
      </main>
    </>
  );
}
