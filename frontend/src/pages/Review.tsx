import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { download } from "../api/client";
import { useAttribution, useCalls, useCohortBreaches, useCohortSeries, useCompliance, useDecisionQuality, useLeaderboard, useMe } from "../api/hooks";
import type { Attribution, CohortSeries, LeaderRow, ManagerCall, RankBy, Verdict } from "../api/types";
import { CallBox, CallTag } from "../components/Calls";
import { AXIS, EChart, TOOLTIP } from "../components/EChart";
import { type Col, SortTable } from "../components/SortTable";
import { DivergingBar, ErrorBox, Info, Kpi, Loading, Meta, Panel, Seg, Skeleton } from "../components/ui";
import { BUCKET_LABEL, crore, date, pct, plain, pp, ratio, tone } from "../lib/format";
import { ReviewTag } from "./Compliance";
import { C } from "../lib/theme";
import { Welcome } from "../components/Welcome";
import { AiSummary } from "../components/AiSummary";

const VIS: Record<string, string> = { live: "live", monthly: "to the last month end", end: "at the end of the programme" };

export const RANK_LABEL: Record<RankBy, string> = {
  return: "Return",
  excess: "Excess return",
  information_ratio: "Information ratio",
  sharpe: "Sharpe ratio",
};
const RANK_SHORT: Record<RankBy, string> = { return: "Return", excess: "Excess", information_ratio: "Info ratio", sharpe: "Sharpe" };
export const VERDICT: Record<Verdict, { label: string; cls: string; hint: string }> = {
  ahead: { label: "Clearly ahead", cls: "tag-good", hint: "Ahead with 90% confidence: the whole range is above zero" },
  behind: { label: "Clearly behind", cls: "tag-bad", hint: "Behind with 90% confidence: the whole range is below zero" },
  inconclusive: { label: "Too close", cls: "tag-neutral", hint: "The 90% range spans zero: skill cannot be told from luck yet" },
  too_early: { label: "Too early", cls: "tag-neutral", hint: "Not enough history for a confidence range" },
};
export function VerdictTag({ v }: { v: Verdict | null | undefined }) {
  if (!v) return <span className="muted">—</span>;
  return <span className={`tag ${VERDICT[v].cls}`} title={VERDICT[v].hint}>{VERDICT[v].label}</span>;
}

const who = (r: { code: string; participant?: string | null; name: string }) => r.participant ?? `${r.code}, ${r.name}`;
const EXTRA = new Set(["vol", "te", "as", "turn", "hit", "mdd"]);

/** The answer leadership opened the page for, in one sentence. */
function headline(shadow: LeaderRow[], clearlyAhead: number, n: number, against: string): string {
  const lead = [...shadow].sort((a, b) => (a.rank ?? 99) - (b.rank ?? 99))[0];
  if (!lead) return "No manager has results yet.";
  const gap = lead.excess_return;
  const first = `${who(lead)} leads, ${pp(Math.abs(gap), 2).replace("+", "").replace(" ", "\u00a0")} a year ${gap >= 0 ? "ahead of" : "behind"} ${against}.`;
  const second = clearlyAhead > 0 ? ` ${clearlyAhead} of ${n} are clearly ahead.` : " None is clearly ahead yet.";
  return first + second;
}

function Scatter({ rows, focus, onFocus }: { rows: LeaderRow[]; focus: string | null; onFocus: (id: string) => void }) {
  const option = useMemo(() => {
    const pts = rows.map((r) => ({
      value: [+(r.volatility * 100).toFixed(2), +(r.annualised_return * 100).toFixed(2)],
      id: r.portfolio_id,
      name: r.kind === "real_fund" ? "Real fund" : r.code,
      r,
      symbolSize: r.kind === "real_fund" ? 16 : r.portfolio_id === focus ? 16 : 11,
      itemStyle: {
        color: r.kind === "real_fund" ? C.fund : r.portfolio_id === focus ? C.you : C.otherHi,
        borderColor: C.panel,
        borderWidth: 1.5,
      },
      label: { show: r.kind === "real_fund" || r.portfolio_id === focus, formatter: r.kind === "real_fund" ? "Real fund" : r.code, position: "right", color: C.ink, fontWeight: 600, fontSize: 12 },
    }));
    return {
      grid: { left: 48, right: 20, top: 12, bottom: 40 },
      tooltip: {
        ...TOOLTIP,
        trigger: "item",
        formatter: (p: { data: { r: LeaderRow } }) => {
          const r = p.data.r;
          return `<div style="font-weight:600;margin-bottom:4px">${r.kind === "real_fund" ? "Real fund" : r.code}</div>Return ${pct(r.annualised_return, 1, true)} a year<br/>Volatility ${pct(r.volatility, 1)}<br/>Sharpe ${ratio(r.sharpe)}${r.kind === "shadow" ? `<br/>Information ratio ${ratio(r.information_ratio)}` : ""}`;
        },
      },
      xAxis: { type: "value", name: "Volatility, annualised", nameLocation: "middle", nameGap: 28, nameTextStyle: { color: C.muted, fontSize: 11 }, scale: true, ...AXIS, axisLabel: { ...AXIS.axisLabel, formatter: (v: number) => `${v}%` } },
      yAxis: { type: "value", name: "Return, annualised", nameLocation: "middle", nameGap: 40, nameTextStyle: { color: C.muted, fontSize: 11 }, scale: true, ...AXIS, axisLabel: { ...AXIS.axisLabel, formatter: (v: number) => `${v}%` } },
      series: [{ type: "scatter", data: pts, cursor: "pointer", emphasis: { scale: 1.3 } }],
    };
  }, [rows, focus]);
  return (
    <EChart
      option={option}
      height={300}
      label={`Risk and return of ${rows.length} portfolios. Select a point to focus on a participant.`}
      onClick={(p) => {
        const d = p.data as { id?: string; r?: LeaderRow } | undefined;
        if (d?.id && d.r?.kind === "shadow") onFocus(d.id);
      }}
    />
  );
}

function NavChart({ s, focus }: { s: CohortSeries; focus: string | null }) {
  const option = useMemo(() => {
    const dates = s.benchmark.dates;
    const idx = new Map(dates.map((d, i) => [d, i]));
    const rebase = (ds: string[], vs: number[]) => {
      const out: (number | null)[] = new Array(dates.length).fill(null);
      const b = vs[0];
      ds.forEach((d, i) => {
        const j = idx.get(d);
        const v = vs[i];
        if (j != null && b && v != null) out[j] = +((v / b - 1) * 100).toFixed(3);
      });
      return out;
    };
    const ordered = [...s.series].sort((a, b) => (a.kind === "real_fund" ? 1 : 0) - (b.kind === "real_fund" ? 1 : 0) || (a.portfolio_id === focus ? 1 : 0) - (b.portfolio_id === focus ? 1 : 0));
    return {
      grid: { left: 48, right: 16, top: 12, bottom: 28 },
      tooltip: {
        ...TOOLTIP,
        formatter: (ps: { seriesName: string; value: number | null; dataIndex: number; color: string }[]) => {
          const shown = ps.filter((p) => p.value != null).sort((a, b) => (b.value ?? 0) - (a.value ?? 0));
          const pick = shown.filter((p) => p.seriesName === "Real fund" || p.seriesName === s.labels.benchmark || p.seriesName.startsWith("•"));
          const top = shown[0], bottom = shown[shown.length - 1];
          const line = (p: { seriesName: string; value: number | null; color: string }) => `<div style="display:flex;justify-content:space-between;gap:16px"><span>${p.seriesName.replace("•", "")}</span><b>${pct((p.value ?? 0) / 100, 2, true)}</b></div>`;
          return `<div style="font-weight:600;margin-bottom:6px">${date(dates[ps[0]?.dataIndex ?? 0])}</div>${pick.map(line).join("")}${top && bottom ? `<div style="color:${C.muted};border-top:1px solid ${C.line};margin-top:6px;padding-top:6px">Range across the cohort ${pct((bottom.value ?? 0) / 100, 1, true)} to ${pct((top.value ?? 0) / 100, 1, true)}</div>` : ""}`;
        },
      },
      xAxis: { type: "category", data: dates, boundaryGap: false, ...AXIS, splitLine: { show: false }, axisLabel: { ...AXIS.axisLabel, formatter: (v: string) => date(v, false), hideOverlap: true } },
      yAxis: { type: "value", scale: true, ...AXIS, axisLabel: { ...AXIS.axisLabel, formatter: (v: number) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v)}%` } },
      series: [
        { name: s.labels.benchmark, type: "line", data: rebase(s.benchmark.dates, s.benchmark.level), symbol: "none", lineStyle: { color: C.bench, width: 1.6, type: [4, 3] }, z: 3 },
        ...ordered.map((x) => {
          const fund = x.kind === "real_fund", me = x.portfolio_id === focus;
          return {
            name: fund ? "Real fund" : me ? `•${x.code}` : x.code,
            type: "line",
            data: rebase(x.dates, x.nav),
            symbol: "none",
            connectNulls: true,
            lineStyle: { color: fund ? C.fund : me ? C.you : C.other, width: fund || me ? 2.4 : 1 },
            z: fund || me ? 5 : 2,
          };
        }),
      ],
    };
  }, [s, focus]);
  return <EChart option={option} height={300} label="Growth of every portfolio in the cohort since the start, against the real fund and the benchmark" />;
}

function AttributionPanel({ a, label, part }: { a: Attribution; label: string; part: "summary" | "segments" }) {
  const segs = [...a.segments].sort((x, y) => Math.abs(y.total) - Math.abs(x.total)).slice(0, 10);
  const max = Math.max(1e-6, ...segs.map((s) => Math.max(Math.abs(s.allocation), Math.abs(s.selection))));
  const alloc = a.segments.reduce((t, s) => t + s.allocation, 0);
  const sel = a.segments.reduce((t, s) => t + s.selection, 0);
  const other = a.excess - a.explained - a.trading_costs_fees;
  const steps: [string, number][] = [
    ["Allocation", alloc],
    ["Selection", sel],
    ["Costs and fees", a.trading_costs_fees],
    ["Timing", other],
  ];
  const stepMax = Math.max(1e-6, ...steps.map(([, v]) => Math.abs(v)));
  const buckets = Object.entries(a.by_bucket).filter(([, v]) => Math.abs(v.allocation + v.selection) >= 5e-5);
  if (part === "segments") {
    return (
      <>
        <h3 style={{ margin: "4px 0 2px" }}>Top segments</h3>
        <div className="row small muted" style={{ gridTemplateColumns: "var(--seg-cols)", borderTop: 0 }}>
          <span>Segment, your weight and the fund's</span><span style={{ textAlign: "right" }}>Total</span><span style={{ textAlign: "center" }}>Allocation</span><span style={{ textAlign: "center" }}>Selection</span>
        </div>
        {segs.map((s) => (
          <div key={s.segment} className="row" style={{ gridTemplateColumns: "var(--seg-cols)" }}>
            <span style={{ minWidth: 0 }}>
              <span style={{ fontWeight: 500 }}>{s.segment.replace("Equity: ", "")}</span>
              <span className="small muted n"> {pct(s.avg_weight, 1)} vs {pct(s.avg_weight_fund, 1)}</span>
            </span>
            <span className={`n ${tone(s.total)}`} style={{ textAlign: "right", fontWeight: 600 }}>{pp(s.total, 2)}</span>
            <span title={`Allocation ${pp(s.allocation, 2)}`}><DivergingBar value={s.allocation} max={max} /></span>
            <span title={`Selection ${pp(s.selection, 2)}`}><DivergingBar value={s.selection} max={max} /></span>
          </div>
        ))}
      </>
    );
  }
  return (
    <>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(3,minmax(0,1fr))", gap: 12, margin: "14px 0 6px" }}>
        <div><div className="kpi-label">{label}</div><div className="kpi-value n" style={{ fontSize: 20 }}>{pct(a.portfolio_return, 2, true)}</div></div>
        <div><div className="kpi-label">Real fund</div><div className="kpi-value n" style={{ fontSize: 20 }}>{pct(a.comparison_return, 2, true)}</div></div>
        <div><div className="kpi-label">Difference</div><div className={`kpi-value n ${tone(a.excess)}`} style={{ fontSize: 20 }}>{pp(a.excess, 2)}</div></div>
      </div>
      <h3 style={{ margin: "16px 0 2px" }}>Where it came from</h3>
      {steps.map(([k, v]) => (
        <div key={k} className="row" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(60px,140px) 84px" }}>
          <span>{k}</span>
          <DivergingBar value={v} max={stepMax} />
          <span className={`n ${tone(v)}`} style={{ textAlign: "right", fontWeight: 600 }}>{pp(v, 2)}</span>
        </div>
      ))}
      {buckets.length > 1 && (
        <div className="small muted" style={{ marginTop: 8 }}>
          By asset class: {buckets.map(([k, v]) => `${BUCKET_LABEL[k] ?? k} ${pp(v.allocation + v.selection, 2)}`).join(", ")}
        </div>
      )}
    </>
  );
}

function Focus({ row, cohortVis, cid, calls }: { row: LeaderRow; cohortVis: string; cid: string; calls: ManagerCall[] | null }) {
  const at = useAttribution(row.portfolio_id);
  const dq = useDecisionQuality(row.portfolio_id);
  return (
    <Panel
      className="s12"
      title={`${row.participant ?? row.name} against the real fund`}
      info="Brinson-Fachler attribution, daily and linked. Effects are percentage points of return."
      sub={`${row.code}, ${row.name}. ${row.decisions} decisions${row.open_breaches ? `, ${row.open_breaches} open breach${row.open_breaches > 1 ? "es" : ""}` : ""}.`}
      right={<Link className="btn" to={`/p/${row.portfolio_id}/overview`}>Open portfolio</Link>}
    >
      {calls && <div style={{ marginBottom: 16 }}><CallBox key={row.portfolio_id} cid={cid} pid={row.portfolio_id} who={row.participant ?? row.name} history={calls} /></div>}
      <div style={{ marginBottom: 20 }}><AiSummary key={row.portfolio_id} pid={row.portfolio_id} who={row.participant ?? row.name} /></div>
      <div className="split">
      <div>
      {at.isLoading ? <Skeleton height={220} /> : at.error ? <ErrorBox error={at.error} /> : at.data ? <AttributionPanel a={at.data} label={row.code} part="summary" /> : <div className="empty">Not enough history to attribute yet.</div>}
      <h3 style={{ margin: "20px 0 2px", display: "flex", alignItems: "center" }}>Decision quality<Info text="Share of decisions that beat the benchmark, by conviction 1 to 5. Red bars lost money on average." /></h3>
      {dq.data ? (
        <>
          <div className="row" style={{ gridTemplateColumns: "repeat(3,minmax(0,1fr))" }}>
            <span><span className="small muted">Hit rate</span><br /><b className="n">{row.hit_rate != null ? pct(row.hit_rate, 0) : "—"}</b> <span className="small muted">of {dq.data.scored}</span></span>
            <span><span className="small muted">Conviction pays?</span><br /><b className="n">{ratio(dq.data.conviction_correlation)}</b> <span className="small muted">corr.</span></span>
            <span><span className="small muted">Overrides</span><br /><b className="n">{dq.data.overrides}</b></span>
          </div>
          <div style={{ display: "flex", gap: 4, alignItems: "flex-end", height: 64, marginTop: 8 }} aria-label="Hit rate by conviction, 1 to 5">
            {["1", "2", "3", "4", "5"].map((k) => {
              const c = dq.data.by_conviction[k];
              return (
                <div key={k} style={{ flex: 1, textAlign: "center" }} title={c ? `Conviction ${k}: ${c.decisions} decisions, ${pct(c.hit_rate, 0)} beat the benchmark, average ${pp(c.avg_excess, 1)}` : `Conviction ${k}: none`}>
                  <div style={{ height: 44, display: "flex", alignItems: "flex-end" }}>
                    <div style={{ width: "100%", height: `${Math.max(2, (c?.hit_rate ?? 0) * 44)}px`, background: c ? (c.avg_excess >= 0 ? "var(--you)" : "var(--bad-soft)") : "var(--line)", borderRadius: "3px 3px 0 0" }} />
                  </div>
                  <div className="small muted">{k}</div>
                </div>
              );
            })}
          </div>
        </>
      ) : dq.error ? <ErrorBox error={dq.error} /> : <Skeleton height={100} />}
      {cohortVis !== "live" && <div className="small muted" style={{ marginTop: 10 }}>Shown {VIS[cohortVis]}.</div>}
      </div>
      <div>{at.data ? <AttributionPanel a={at.data} label={row.code} part="segments" /> : null}</div>
      </div>
    </Panel>
  );
}

function Breaches({ cid }: { cid: string }) {
  const q = useCohortBreaches(cid);
  const [open, setOpen] = useState<"open" | "all">("open");
  const rows = (q.data ?? []).filter((b) => open === "all" || !b.closed_on);
  return (
    <Panel flush className="s12" title="Limit breaches" info="Passive breaches from market moves must be cured by the date shown. Active breaches are blocked before they happen. Compliance decides on each." right={<Seg label="Breaches" value={open} onChange={setOpen} options={[{ value: "open", label: "Open" }, { value: "all", label: "All" }]} />}>
      {q.error ? <div style={{ padding: 16 }}><ErrorBox error={q.error} /></div> : rows.length === 0 ? (
        <div className="empty">{open === "open" ? "No open breaches." : "No breaches in this programme."}</div>
      ) : (
        <div className="scroll-x">
          <table className="t">
            <thead><tr><th scope="col">Portfolio</th><th scope="col" className="l">Rule</th><th scope="col" className="l">Subject</th><th scope="col">Worst</th><th scope="col">Limit</th><th scope="col">Opened</th><th scope="col">Cure by</th><th scope="col">Closed</th><th scope="col" className="l">Compliance</th></tr></thead>
            <tbody>
              {rows.map((b) => (
                <tr key={b.id}>
                  <th scope="row">{b.portfolio_id ? <Link to={`/p/${b.portfolio_id}/overview`}>{b.code}</Link> : b.code}</th>
                  <td className="l">{b.rule_name} <span className={`tag ${b.severity === "hard" ? "tag-bad" : "tag-warn"}`}>{b.severity === "hard" ? "Hard" : "Soft"}</span></td>
                  <td className="l">{b.subject || "Portfolio"}</td>
                  <td className="n neg">{pct(b.worst_value, 2)}</td>
                  <td className="n">{pct(b.limit, 2)}</td>
                  <td className="n">{date(b.opened_on)}</td>
                  <td className="n">{date(b.cure_by)}</td>
                  <td className="n">{b.closed_on ? date(b.closed_on) : <span className="tag tag-bad">Open</span>}</td>
                  <td className="l"><ReviewTag brief={b.compliance} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

/** The three things leadership should look at today, each a sentence and a link. */
function Attention({ cid, shadow, pending, late, openBreaches }: { cid: string; shadow: LeaderRow[]; pending: number; late: number; openBreaches: number }) {
  const ranked = [...shadow].sort((a, b) => (a.rank ?? 99) - (b.rank ?? 99));
  const top = ranked.slice(0, 3);
  const items: { tone: string; text: string; to: string; cta: string }[] = [];
  items.push({ tone: "good", text: `Top three: ${top.map((r) => `${who(r)} ${pp(r.excess_return, 2)}`).join(", ")}.`, to: `/review/${cid}/leaderboard`, cta: "See all managers" });
  items.push(pending
    ? { tone: late ? "bad" : "warn", text: `${pending} compliance decision${pending === 1 ? " is" : "s are"} waiting${late ? `, ${late} late` : ""}.`, to: `/compliance/${cid}`, cta: "Open compliance" }
    : { tone: "good", text: "Compliance has no decisions waiting.", to: `/compliance/${cid}`, cta: "Open compliance" });
  items.push(openBreaches
    ? { tone: "warn", text: `${openBreaches} limit breach${openBreaches === 1 ? " is" : "es are"} open, each with a date to cure it by.`, to: `/review/${cid}/breaches`, cta: "See breaches" }
    : { tone: "good", text: "No manager is outside a limit today.", to: `/review/${cid}/breaches`, cta: "See past breaches" });
  return (
    <Panel className="s12" title="Today">
      <ul className="attention">
        {items.map((i) => (
          <li key={i.cta}>
            <span className={`dot dot-${i.tone === "good" ? "ok" : i.tone === "bad" ? "breach" : "warn"}`} aria-hidden="true">{i.tone === "good" ? "✓" : "!"}</span>
            <span>{i.text}</span>
            <Link to={i.to}>{i.cta}</Link>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

export function ReviewPage() {
  const params = useParams();
  const cid = params.cid ?? "";
  const view = params.view === "leaderboard" || params.view === "breaches" ? params.view : "overview";
  const me = useMe();
  const isReviewer = !!me.data?.roles.includes("reviewer" as never);
  const [vs, setVs] = useState<"fund" | "benchmark">("fund");
  const [rankBy, setRankBy] = useState<RankBy>("return");
  const lb = useLeaderboard(cid, vs, rankBy);
  const comp = useCompliance(cid);
  const callsQ = useCalls(cid, isReviewer);
  const callsBy = callsQ.data?.calls;
  const series = useCohortSeries(cid);
  const [focus, setFocus] = useState<string | null>(null);
  const [dlErr, setDlErr] = useState<unknown>(null);
  const [more, setMore] = useState(false);
  const cohort = me.data?.cohorts.find((c) => c.id === cid);
  const rows = lb.data?.rows ?? [];
  const shadow = rows.filter((r) => r.kind === "shadow");
  const fund = rows.find((r) => r.kind === "real_fund");
  const focusId = focus ?? shadow.slice().sort((a, b) => (a.rank ?? 99) - (b.rank ?? 99))[0]?.portfolio_id ?? null;
  const focusRow = shadow.find((r) => r.portfolio_id === focusId) ?? null;
  const excess = shadow.map((r) => r.excess_return).sort((a, b) => a - b);
  const openBreaches = shadow.reduce((t, r) => t + r.open_breaches, 0);
  const median = excess.length ? (excess.length % 2 ? excess[(excess.length - 1) / 2]! : (excess[excess.length / 2 - 1]! + excess[excess.length / 2]!) / 2) : null;

  const cols: Col<LeaderRow>[] = useMemo(() => [
    { key: "rank", label: "#", value: (r) => (r.kind === "real_fund" ? 999 : r.rank ?? 998), render: (r) => (r.kind === "real_fund" ? <span className="muted">—</span> : <span className="n">{r.rank}</span>), width: "44px" },
    {
      key: "name", label: "Portfolio", align: "left", value: (r) => r.code,
      render: (r) => (
        <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
          <span aria-hidden="true" style={{ width: 8, height: 8, borderRadius: 4, background: r.kind === "real_fund" ? C.fund : r.portfolio_id === focusId ? C.you : C.other }} />
          {r.kind === "real_fund" ? <b>Real fund</b> : <span><b>{r.participant ?? r.name}</b><span className="muted" style={{ whiteSpace: "nowrap" }}> {r.code}</span></span>}
        </span>
      ),
    },
    { key: "verdict", label: "Verdict", align: "left", value: (r) => (r.verdict ? ["ahead", "inconclusive", "too_early", "behind"].indexOf(r.verdict) : null), render: (r) => (r.kind === "real_fund" && vs === "fund" ? <span className="muted">—</span> : <VerdictTag v={r.verdict} />) },
    ...(callsBy ? [{ key: "call", label: "Call", align: "left" as const, value: (r: LeaderRow) => { const c = callsBy[r.portfolio_id]?.[0]; return c ? ["hire", "shortlist", "watch", "not_now"].indexOf(c.call) : null; }, render: (r: LeaderRow) => (r.kind === "real_fund" ? <span className="muted">—</span> : <CallTag c={callsBy[r.portfolio_id]?.[0]} empty="—" />) }] : []),
    { key: "total", label: "Return", value: (r) => r.total_return, render: (r) => pct(r.total_return, 2, true), className: (r) => tone(r.total_return) },
    { key: "excess", label: vs === "fund" ? "vs fund, a year" : "vs index, a year", value: (r) => r.excess_return, render: (r) => (r.kind === "real_fund" && vs === "fund" ? "—" : pp(r.excess_return, 2)), className: (r) => (r.kind === "real_fund" && vs === "fund" ? "muted" : tone(r.excess_return)) },
    { key: "ci", label: "90% range", value: (r) => r.excess_ci_low, render: (r) => (r.kind === "real_fund" && vs === "fund" ? "—" : <span className="muted">{pp(r.excess_ci_low, 1).replace(" pp", "")} to {pp(r.excess_ci_high, 1)}</span>) },
    { key: "vol", label: "Volatility", value: (r) => r.volatility, render: (r) => pct(r.volatility, 1) },
    { key: "sharpe", label: "Sharpe", value: (r) => r.sharpe, render: (r) => ratio(r.sharpe) },
    { key: "ir", label: "Info ratio", value: (r) => (r.kind === "real_fund" && vs === "fund" ? null : r.information_ratio), render: (r) => (r.kind === "real_fund" && vs === "fund" ? "—" : ratio(r.information_ratio)) },
    { key: "mdd", label: "Worst fall", value: (r) => r.max_drawdown, render: (r) => pct(r.max_drawdown, 1) },
    { key: "te", label: "Tracking error", value: (r) => r.tracking_error, render: (r) => (r.kind === "real_fund" && vs === "fund" ? "—" : pct(r.tracking_error, 1)) },
    { key: "as", label: "Active share", value: (r) => r.active_share, render: (r) => (r.active_share == null ? "—" : pct(r.active_share, 0)) },
    { key: "turn", label: "Turnover", value: (r) => r.turnover, render: (r) => (r.turnover == null ? "—" : pct(r.turnover, 0)) },
    { key: "hit", label: "Hit rate", value: (r) => r.hit_rate, render: (r) => (r.hit_rate == null ? "—" : pct(r.hit_rate, 0)) },
    { key: "br", label: "Breaches", value: (r) => r.breaches, render: (r) => (r.open_breaches ? <span className="tag tag-bad">{r.open_breaches} open of {r.breaches}</span> : r.breaches), className: () => "" },
  ], [vs, focusId, callsBy]);

  if (lb.isLoading || me.isLoading) return <div className="page"><Loading /></div>;
  if (lb.error || !lb.data) return <div className="page"><ErrorBox error={lb.error} /></div>;
  const d = lb.data;
  return (
    <>
      <section className="head">
        <div className="head-in">
          <div className="head-row">
            <div>
              <p className="context">{view === "overview" ? cohort?.name ?? "Programme review" : `${view === "leaderboard" ? "Leaderboard" : "Limit breaches"}, ${cohort?.name ?? "programme"}`}</p>
              <h1 className="verdict">
                {view === "overview" && headline(shadow, d.clearly_ahead, d.participants, vs === "fund" ? "the fund" : "the index")}
                {view === "leaderboard" && `${d.beating_comparison} of ${d.participants} managers are ahead of ${vs === "fund" ? "the fund" : "the index"}.`}
                {view === "breaches" && (openBreaches === 0 ? "No limit is breached today." : `${openBreaches} limit breach${openBreaches === 1 ? " is" : "es are"} open.`)}
              </h1>
              {view === "overview" && <Meta items={[
                `${d.participants} managers shadowing ${fund?.name ?? "the real fund"}`,
                cohort && `${date(cohort.start_date)} to ${date(cohort.end_date)}`,
                `results to ${date(d.as_of)}`,
                cohort && cohort.reviewer_visibility !== "live" && `shown ${VIS[cohort.reviewer_visibility]}`,
              ]} />}
              {view === "leaderboard" && <p className="meta">Select a manager to see where their difference came from, or open their portfolio. Results to {date(d.as_of)}.</p>}
              {view === "breaches" && <p className="meta">A breach usually happens when prices move. Each must be cured by its date, and compliance records a decision on every one.</p>}
            </div>
            <div className="actions no-print">
              {view !== "breaches" && <Seg label="Compare with" value={vs} onChange={setVs} options={[{ value: "fund", label: "vs the fund" }, { value: "benchmark", label: "vs the index" }]} />}
              {view === "leaderboard" && <button type="button" className="btn" onClick={() => { setDlErr(null); download(`/cohorts/${cid}/export.csv?vs=${vs}&rank_by=${rankBy}`, `leaderboard-${d.as_of ?? ""}-vs-${vs}.csv`).catch(setDlErr); }}>Download CSV</button>}
              {view === "overview" && isReviewer && <Link className="btn btn-primary" to={`/report/${cid}`}>Board report</Link>}
            </div>
          </div>
          {view === "overview" && (
          <div className="kpis">
            <Kpi label={`Ahead of the ${vs === "fund" ? "fund" : "index"}`} value={`${d.beating_comparison} of ${d.participants}`} sub={`${d.clearly_ahead} clearly ahead, ${d.clearly_behind} clearly behind`} info="Clearly ahead or behind means the 90% confidence range of excess return is wholly above or below zero." />
            <Kpi accent={median != null && median < 0 ? "bad" : "good"} label="Median manager" value={pp(median, 2)} sub="a year, after costs" />
            <Kpi label="Real fund" value={fund ? pct(fund.total_return, 2, true) : "—"} sub={fund ? `Sharpe ${ratio(fund.sharpe)}` : undefined} />
            <Kpi label="Best information ratio" value={shadow.length ? ratio(Math.max(...shadow.map((r) => r.information_ratio))) : "—"} sub={shadow.length ? who(shadow.reduce((a, b) => (b.information_ratio > a.information_ratio ? b : a))) : undefined} />
            <Kpi label="Fund size" value={fund?.net_assets ? crore(fund.net_assets, 0) : "—"} info="Every shadow portfolio receives the real fund's daily subscriptions and redemptions." />
            <Kpi accent={shadow.some((r) => r.open_breaches) ? "warn" : undefined} label="Open breaches" value={shadow.reduce((t, r) => t + r.open_breaches, 0)} sub={`${shadow.reduce((t, r) => t + r.breaches, 0)} since the start`} />
          </div>
          )}
        </div>
      </section>
      <main className="page">
        {dlErr ? <ErrorBox error={dlErr} /> : null}
        {view === "overview" && isReviewer && <Welcome kind="leadership" />}
        <div className="grid">
          {view === "overview" && (
            <>
              <Attention cid={cid} shadow={shadow} pending={comp.data?.counts.pending ?? 0} late={comp.data?.counts.late ?? 0} openBreaches={openBreaches} />
          <Panel className="s8" title="Growth since the start" info="Every shadow portfolio rebased to its start. Select a dot or a table row to focus on a manager.">
            <div className="legend">
              <span><span className="sw" style={{ background: C.you }} />{focusRow ? who(focusRow) : "In focus"}</span>
              <span><span className="sw" style={{ background: C.fund }} />Real fund</span>
              <span><span className="sw" style={{ background: C.other }} />Others</span>
              <span><span className="sw dash" />{series.data?.labels.benchmark ?? "Benchmark"}</span>
            </div>
            {series.data ? <NavChart s={series.data} focus={focusId} /> : series.error ? <ErrorBox error={series.error} /> : <Skeleton height={300} />}
          </Panel>
          <Panel className="s4" title="Risk and return" sub="Annualised. Select a dot to focus on a manager.">
            <Scatter rows={rows} focus={focusId} onFocus={setFocus} />
          </Panel>
            </>
          )}
          {view === "leaderboard" && (
            <>
          <Panel flush className="s12" title={`Ranked by ${RANK_LABEL[d.rank_by].toLowerCase()}`} info={`Excess return is annualised against ${d.comparison_label}. The 90% range comes from a block bootstrap of daily returns. Active share: how much differs from the real fund today (0% a copy). Returns are Direct plan after TER and trading costs.`}
            right={<Seg<RankBy> label="Rank by" value={rankBy} onChange={setRankBy} options={(Object.keys(RANK_LABEL) as RankBy[]).map((k) => ({ value: k, label: RANK_SHORT[k] }))} />}>
            <SortTable key={`${rankBy}-${more}`} rows={rows} cols={more ? cols : cols.filter((c) => !EXTRA.has(c.key))} rowKey={(r) => r.portfolio_id} initial={{ key: "rank", dir: 1 }} selected={focusId} rowClass={(r) => (r.kind === "real_fund" ? "fund" : undefined)} onRowClick={(r) => r.kind === "shadow" && setFocus(r.portfolio_id)} minWidth={more ? 1320 : 0} caption="Leaderboard" />
            <div className="small muted" style={{ padding: "12px 22px", display: "flex", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
              <span>{plain(shadow[0]?.sessions ?? 0, 0)} sessions. Names are visible to leadership and compliance only.</span>
              <button type="button" className="linkbtn" aria-expanded={more} onClick={() => setMore(!more)}>{more ? "Show fewer measures" : "Show all measures"}</button>
            </div>
          </Panel>
          {focusRow ? <Focus row={focusRow} cohortVis={cohort?.reviewer_visibility ?? "live"} cid={cid} calls={callsBy ? callsBy[focusRow.portfolio_id] ?? [] : null} /> : <Panel className="s12"><div className="empty">No shadow portfolios yet.</div></Panel>}
            </>
          )}
          {view === "breaches" && <Breaches cid={cid} />}
        </div>
      </main>
    </>
  );
}
