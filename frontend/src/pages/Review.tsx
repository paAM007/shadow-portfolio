import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { download } from "../api/client";
import { useAttribution, useCohortBreaches, useCohortSeries, useCompliance, useDecisionQuality, useLeaderboard, useMe } from "../api/hooks";
import type { Attribution, CohortSeries, LeaderRow, RankBy, Verdict } from "../api/types";
import { AXIS, EChart, TOOLTIP } from "../components/EChart";
import { type Col, SortTable } from "../components/SortTable";
import { DivergingBar, ErrorBox, Kpi, Loading, Panel, Seg, Skeleton } from "../components/ui";
import { BUCKET_LABEL, crore, date, pct, plain, pp, ratio, tone } from "../lib/format";
import { ReviewTag } from "./Compliance";

const YOU = "#257DE0", FUND = "#E76624", BENCH = "#7D879B", OTHER = "#B9C2D0";
const VIS: Record<string, string> = { live: "live", monthly: "to the last month end", end: "at the end of the programme" };

export const RANK_LABEL: Record<RankBy, string> = {
  return: "Return",
  excess: "Excess return",
  information_ratio: "Information ratio",
  sharpe: "Sharpe ratio",
};
export const VERDICT: Record<Verdict, { label: string; cls: string; hint: string }> = {
  ahead: { label: "Clearly ahead", cls: "tag-good", hint: "Ahead with 90% confidence: the whole range is above zero" },
  behind: { label: "Clearly behind", cls: "tag-bad", hint: "Behind with 90% confidence: the whole range is below zero" },
  inconclusive: { label: "Too close to call", cls: "tag-neutral", hint: "The 90% range spans zero: skill cannot be told from luck yet" },
  too_early: { label: "Too early", cls: "tag-neutral", hint: "Not enough history for a confidence range" },
};
export function VerdictTag({ v }: { v: Verdict | null | undefined }) {
  if (!v) return <span className="muted">—</span>;
  return <span className={`tag ${VERDICT[v].cls}`} title={VERDICT[v].hint}>{VERDICT[v].label}</span>;
}

const who = (r: { code: string; participant?: string | null; name: string }) => (r.participant ? `${r.code}, ${r.participant}` : `${r.code}, ${r.name}`);

function Scatter({ rows, focus, onFocus }: { rows: LeaderRow[]; focus: string | null; onFocus: (id: string) => void }) {
  const option = useMemo(() => {
    const pts = rows.map((r) => ({
      value: [+(r.volatility * 100).toFixed(2), +(r.annualised_return * 100).toFixed(2)],
      id: r.portfolio_id,
      name: r.kind === "real_fund" ? "Real fund" : r.code,
      r,
      symbolSize: r.kind === "real_fund" ? 16 : r.portfolio_id === focus ? 16 : 11,
      itemStyle: {
        color: r.kind === "real_fund" ? FUND : r.portfolio_id === focus ? YOU : "#7FA9DD",
        borderColor: "#fff",
        borderWidth: 1.5,
      },
      label: { show: r.kind === "real_fund" || r.portfolio_id === focus, formatter: r.kind === "real_fund" ? "Real fund" : r.code, position: "right", color: "#0F1729", fontWeight: 600, fontSize: 12 },
    }));
    return {
      grid: { left: 52, right: 24, top: 16, bottom: 44 },
      tooltip: {
        ...TOOLTIP,
        trigger: "item",
        formatter: (p: { data: { r: LeaderRow } }) => {
          const r = p.data.r;
          return `<div style="font-weight:600;margin-bottom:4px">${r.kind === "real_fund" ? "Real fund" : r.code}</div>Return ${pct(r.annualised_return, 1, true)} a year<br/>Volatility ${pct(r.volatility, 1)}<br/>Sharpe ${ratio(r.sharpe)}${r.kind === "shadow" ? `<br/>Information ratio ${ratio(r.information_ratio)}` : ""}`;
        },
      },
      xAxis: { type: "value", name: "Volatility, annualised", nameLocation: "middle", nameGap: 28, nameTextStyle: { color: "#5A6478", fontSize: 12 }, scale: true, ...AXIS, axisLabel: { ...AXIS.axisLabel, formatter: (v: number) => `${v}%` } },
      yAxis: { type: "value", name: "Return, annualised", nameLocation: "middle", nameGap: 40, nameTextStyle: { color: "#5A6478", fontSize: 12 }, scale: true, ...AXIS, axisLabel: { ...AXIS.axisLabel, formatter: (v: number) => `${v}%` } },
      series: [{ type: "scatter", data: pts, cursor: "pointer", emphasis: { scale: 1.3 } }],
    };
  }, [rows, focus]);
  return (
    <EChart
      option={option}
      height={360}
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
          return `<div style="font-weight:600;margin-bottom:6px">${date(dates[ps[0]?.dataIndex ?? 0])}</div>${pick.map(line).join("")}${top && bottom ? `<div style="color:#5A6478;border-top:1px solid #EEF1F5;margin-top:6px;padding-top:6px">Range across the cohort ${pct((bottom.value ?? 0) / 100, 1, true)} to ${pct((top.value ?? 0) / 100, 1, true)}</div>` : ""}`;
        },
      },
      xAxis: { type: "category", data: dates, boundaryGap: false, ...AXIS, splitLine: { show: false }, axisLabel: { ...AXIS.axisLabel, formatter: (v: string) => date(v, false), hideOverlap: true } },
      yAxis: { type: "value", scale: true, ...AXIS, axisLabel: { ...AXIS.axisLabel, formatter: (v: number) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v)}%` } },
      series: [
        { name: s.labels.benchmark, type: "line", data: rebase(s.benchmark.dates, s.benchmark.level), symbol: "none", lineStyle: { color: BENCH, width: 1.6, type: [4, 3] }, z: 3 },
        ...ordered.map((x) => {
          const fund = x.kind === "real_fund", me = x.portfolio_id === focus;
          return {
            name: fund ? "Real fund" : me ? `•${x.code}` : x.code,
            type: "line",
            data: rebase(x.dates, x.nav),
            symbol: "none",
            connectNulls: true,
            lineStyle: { color: fund ? FUND : me ? YOU : OTHER, width: fund || me ? 2.4 : 1 },
            z: fund || me ? 5 : 2,
          };
        }),
      ],
    };
  }, [s, focus]);
  return <EChart option={option} height={300} label="Growth of every portfolio in the cohort since the start, against the real fund and the benchmark" />;
}

function AttributionPanel({ a, label }: { a: Attribution; label: string }) {
  const segs = [...a.segments].sort((x, y) => Math.abs(y.total) - Math.abs(x.total)).slice(0, 10);
  const max = Math.max(1e-6, ...segs.map((s) => Math.max(Math.abs(s.allocation), Math.abs(s.selection))));
  const alloc = a.segments.reduce((t, s) => t + s.allocation, 0);
  const sel = a.segments.reduce((t, s) => t + s.selection, 0);
  const other = a.excess - a.explained - a.trading_costs_fees;
  const steps: [string, number][] = [
    ["Asset and sector allocation", alloc],
    ["Security selection", sel],
    ["Trading costs and fees", a.trading_costs_fees],
    ["Timing and flows within periods", other],
  ];
  const stepMax = Math.max(1e-6, ...steps.map(([, v]) => Math.abs(v)));
  const buckets = Object.entries(a.by_bucket).filter(([, v]) => Math.abs(v.allocation + v.selection) >= 5e-5);
  return (
    <>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(3,minmax(0,1fr))", gap: 12, margin: "14px 0 6px" }}>
        <div><div className="kpi-label">{label}</div><div className="kpi-value n" style={{ fontSize: 20 }}>{pct(a.portfolio_return, 2, true)}</div></div>
        <div><div className="kpi-label">Real fund</div><div className="kpi-value n" style={{ fontSize: 20 }}>{pct(a.comparison_return, 2, true)}</div></div>
        <div><div className="kpi-label">Difference</div><div className={`kpi-value n ${tone(a.excess)}`} style={{ fontSize: 20 }}>{pp(a.excess, 2)}</div></div>
      </div>
      <h3 style={{ fontSize: 13, margin: "14px 0 2px" }}>Where the difference came from</h3>
      {steps.map(([k, v]) => (
        <div key={k} className="row" style={{ gridTemplateColumns: "minmax(0,1fr) 140px 64px" }}>
          <span>{k}</span>
          <DivergingBar value={v} max={stepMax} />
          <span className={`n ${tone(v)}`} style={{ textAlign: "right", fontWeight: 600 }}>{pp(v, 2)}</span>
        </div>
      ))}
      {buckets.length > 1 && (
        <div className="small muted" style={{ marginTop: 8 }}>
          By asset class: {buckets.map(([k, v]) => `${BUCKET_LABEL[k] ?? k} ${pp(v.allocation + v.selection, 2)}`).join(" · ")}
        </div>
      )}
      <h3 style={{ fontSize: 13, margin: "16px 0 2px" }}>Largest contributions by segment</h3>
      <div className="row small muted" style={{ gridTemplateColumns: "minmax(0,1fr) 76px 100px 100px", borderTop: 0 }}>
        <span>Segment, average weight vs fund</span><span style={{ textAlign: "right" }}>Total</span><span style={{ textAlign: "center" }}>Allocation</span><span style={{ textAlign: "center" }}>Selection</span>
      </div>
      {segs.map((s) => (
        <div key={s.segment} className="row" style={{ gridTemplateColumns: "minmax(0,1fr) 76px 100px 100px" }}>
          <span style={{ minWidth: 0 }}>
            <span style={{ fontWeight: 500 }}>{s.segment}</span>
            <span className="small muted n"> {pct(s.avg_weight, 1)} vs {pct(s.avg_weight_fund, 1)}</span>
          </span>
          <span className={`n ${tone(s.total)}`} style={{ textAlign: "right", fontWeight: 600 }}>{pp(s.total, 2)}</span>
          <span title={`Allocation ${pp(s.allocation, 2)}`}><DivergingBar value={s.allocation} max={max} /></span>
          <span title={`Selection ${pp(s.selection, 2)}`}><DivergingBar value={s.selection} max={max} /></span>
        </div>
      ))}
      <div className="small muted" style={{ marginTop: 10 }}>
        Brinson-Fachler, daily, linked over {date(a.start)} to {date(a.end)}. Effects are in percentage points of return.
      </div>
    </>
  );
}

function Focus({ row, cohortVis }: { row: LeaderRow; cohortVis: string }) {
  const at = useAttribution(row.portfolio_id);
  const dq = useDecisionQuality(row.portfolio_id);
  return (
    <Panel
      className="s5"
      title={`Why ${row.code} is ${row.excess_return >= 0 ? "ahead of" : "behind"} the real fund`}
      sub={`${who(row)} · ${row.decisions} decisions · ${row.open_breaches ? `${row.open_breaches} open breach${row.open_breaches > 1 ? "es" : ""}` : "no open breaches"}`}
      right={<Link className="btn" to={`/p/${row.portfolio_id}/overview`}>Open portfolio</Link>}
    >
      {at.isLoading ? <Skeleton height={320} /> : at.error ? <ErrorBox error={at.error} /> : at.data ? <AttributionPanel a={at.data} label={row.code} /> : <div className="empty">Not enough history to attribute yet.</div>}
      <h3 style={{ fontSize: 13, margin: "18px 0 2px" }}>Decision quality</h3>
      {dq.data ? (
        <>
          <div className="row" style={{ gridTemplateColumns: "repeat(3,minmax(0,1fr))" }}>
            <span><span className="small muted">Beat the benchmark</span><br /><b className="n">{row.hit_rate != null ? pct(row.hit_rate, 0) : "—"}</b> <span className="small muted">of {dq.data.scored} scored</span></span>
            <span><span className="small muted">Conviction vs outcome</span><br /><b className="n">{ratio(dq.data.conviction_correlation)}</b> <span className="small muted">correlation</span></span>
            <span><span className="small muted">House-limit overrides</span><br /><b className="n">{dq.data.overrides}</b></span>
          </div>
          <div style={{ display: "flex", gap: 4, alignItems: "flex-end", height: 64, marginTop: 8 }} aria-label="Hit rate by conviction, 1 to 5">
            {["1", "2", "3", "4", "5"].map((k) => {
              const c = dq.data.by_conviction[k];
              return (
                <div key={k} style={{ flex: 1, textAlign: "center" }} title={c ? `Conviction ${k}: ${c.decisions} decisions, ${pct(c.hit_rate, 0)} beat the benchmark, average ${pp(c.avg_excess, 1)}` : `Conviction ${k}: none`}>
                  <div style={{ height: 44, display: "flex", alignItems: "flex-end" }}>
                    <div style={{ width: "100%", height: `${Math.max(2, (c?.hit_rate ?? 0) * 44)}px`, background: c ? (c.avg_excess >= 0 ? "var(--you)" : "#E39A93") : "var(--line)", borderRadius: "3px 3px 0 0" }} />
                  </div>
                  <div className="small muted">{k}</div>
                </div>
              );
            })}
          </div>
          <div className="small muted">Share of decisions that beat the benchmark, by conviction 1 to 5. Red bars lost on average.</div>
        </>
      ) : dq.error ? <ErrorBox error={dq.error} /> : <Skeleton height={100} />}
      {cohortVis !== "live" && <div className="small muted" style={{ marginTop: 10 }}>Figures are shown {VIS[cohortVis]}.</div>}
    </Panel>
  );
}

function Breaches({ cid }: { cid: string }) {
  const q = useCohortBreaches(cid);
  const [open, setOpen] = useState<"open" | "all">("open");
  const rows = (q.data ?? []).filter((b) => open === "all" || !b.closed_on);
  return (
    <Panel flush className="s12" title="Limit breaches across the programme" sub="Passive breaches from market moves must be cured by the date shown; active breaches are blocked before they happen. Compliance records a decision on each." right={<Seg label="Breaches" value={open} onChange={setOpen} options={[{ value: "open", label: "Open" }, { value: "all", label: "All" }]} />}>
      {q.error ? <div style={{ padding: 16 }}><ErrorBox error={q.error} /></div> : rows.length === 0 ? (
        <div className="empty">{open === "open" ? "No open breaches." : "No breaches in this programme."}</div>
      ) : (
        <div className="scroll-x">
          <table className="t">
            <thead><tr><th scope="col">Portfolio</th><th scope="col" className="l">Limit</th><th scope="col" className="l">Subject</th><th scope="col">Worst</th><th scope="col">Limit</th><th scope="col">Opened</th><th scope="col">Cure by</th><th scope="col">Closed</th><th scope="col" className="l">Compliance</th></tr></thead>
            <tbody>
              {rows.map((b) => (
                <tr key={b.id}>
                  <th scope="row">{b.portfolio_id ? <Link to={`/p/${b.portfolio_id}/overview`}>{b.code}</Link> : b.code}</th>
                  <td className="l">{b.rule_name} <span className={`tag ${b.severity === "hard" ? "tag-bad" : "tag-warn"}`}>{b.severity === "hard" ? "Hard limit" : "Soft limit"}</span></td>
                  <td className="l">{b.subject || "Whole portfolio"}</td>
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

export function ReviewPage() {
  const { cid = "" } = useParams();
  const me = useMe();
  const [vs, setVs] = useState<"fund" | "benchmark">("fund");
  const [rankBy, setRankBy] = useState<RankBy>("return");
  const lb = useLeaderboard(cid, vs, rankBy);
  const comp = useCompliance(cid);
  const series = useCohortSeries(cid);
  const [focus, setFocus] = useState<string | null>(null);
  const [dlErr, setDlErr] = useState<unknown>(null);
  const cohort = me.data?.cohorts.find((c) => c.id === cid);
  const rows = lb.data?.rows ?? [];
  const shadow = rows.filter((r) => r.kind === "shadow");
  const fund = rows.find((r) => r.kind === "real_fund");
  const focusId = focus ?? shadow.slice().sort((a, b) => (a.rank ?? 99) - (b.rank ?? 99))[0]?.portfolio_id ?? null;
  const focusRow = shadow.find((r) => r.portfolio_id === focusId) ?? null;
  const excess = shadow.map((r) => r.excess_return).sort((a, b) => a - b);
  const median = excess.length ? (excess.length % 2 ? excess[(excess.length - 1) / 2]! : (excess[excess.length / 2 - 1]! + excess[excess.length / 2]!) / 2) : null;

  const cols: Col<LeaderRow>[] = useMemo(() => [
    { key: "rank", label: "#", value: (r) => (r.kind === "real_fund" ? 999 : r.rank ?? 998), render: (r) => (r.kind === "real_fund" ? <span className="muted">—</span> : <span className="n">{r.rank}</span>), width: "44px" },
    {
      key: "name", label: "Portfolio", align: "left", value: (r) => r.code,
      render: (r) => (
        <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
          <span aria-hidden="true" style={{ width: 8, height: 8, borderRadius: 4, background: r.kind === "real_fund" ? FUND : r.portfolio_id === focusId ? YOU : OTHER }} />
          {r.kind === "real_fund" ? <b>Real fund</b> : <span><b>{r.code}</b><span className="muted"> {r.participant ?? r.name}</span></span>}
        </span>
      ),
    },
    { key: "verdict", label: "Skill or luck?", align: "left", value: (r) => (r.verdict ? ["ahead", "inconclusive", "too_early", "behind"].indexOf(r.verdict) : null), render: (r) => (r.kind === "real_fund" && vs === "fund" ? <span className="muted">—</span> : <VerdictTag v={r.verdict} />) },
    { key: "total", label: "Return", value: (r) => r.total_return, render: (r) => pct(r.total_return, 2, true), className: (r) => tone(r.total_return) },
    { key: "excess", label: vs === "fund" ? "vs fund, a year" : "vs index, a year", value: (r) => r.excess_return, render: (r) => (r.kind === "real_fund" && vs === "fund" ? "—" : pp(r.excess_return, 2)), className: (r) => (r.kind === "real_fund" && vs === "fund" ? "muted" : tone(r.excess_return)) },
    { key: "ci", label: "90% range", value: (r) => r.excess_ci_low, render: (r) => (r.kind === "real_fund" && vs === "fund" ? "—" : <span className="muted">{pp(r.excess_ci_low, 1)} to {pp(r.excess_ci_high, 1)}</span>) },
    { key: "vol", label: "Volatility", value: (r) => r.volatility, render: (r) => pct(r.volatility, 1) },
    { key: "sharpe", label: "Sharpe", value: (r) => r.sharpe, render: (r) => ratio(r.sharpe) },
    { key: "ir", label: "Info ratio", value: (r) => (r.kind === "real_fund" && vs === "fund" ? null : r.information_ratio), render: (r) => (r.kind === "real_fund" && vs === "fund" ? "—" : ratio(r.information_ratio)) },
    { key: "mdd", label: "Max drawdown", value: (r) => r.max_drawdown, render: (r) => pct(r.max_drawdown, 1) },
    { key: "te", label: "Tracking error", value: (r) => r.tracking_error, render: (r) => (r.kind === "real_fund" && vs === "fund" ? "—" : pct(r.tracking_error, 1)) },
    { key: "as", label: "Active share", value: (r) => r.active_share, render: (r) => (r.active_share == null ? "—" : pct(r.active_share, 0)) },
    { key: "turn", label: "Turnover", value: (r) => r.turnover, render: (r) => (r.turnover == null ? "—" : pct(r.turnover, 0)) },
    { key: "hit", label: "Hit rate", value: (r) => r.hit_rate, render: (r) => (r.hit_rate == null ? "—" : pct(r.hit_rate, 0)) },
    { key: "br", label: "Breaches", value: (r) => r.breaches, render: (r) => (r.open_breaches ? <span className="tag tag-bad">{r.breaches}, {r.open_breaches} open</span> : r.breaches), className: () => "" },
  ], [vs, focusId]);

  if (lb.isLoading || me.isLoading) return <div className="page"><Loading /></div>;
  if (lb.error || !lb.data) return <div className="page"><ErrorBox error={lb.error} /></div>;
  const d = lb.data;
  return (
    <>
      <section className="head">
        <div className="head-in">
          <div className="head-row" style={{ paddingBottom: 0 }}>
            <div>
              <h1>{cohort?.name ?? "Programme review"}</h1>
              <div className="muted" style={{ marginTop: 4, fontSize: 13 }}>
                {d.participants} shadow portfolios against {fund ? "the real fund" : d.comparison_label}
                {cohort ? ` · ${date(cohort.start_date)} to ${date(cohort.end_date)}` : ""} · results to {date(d.as_of)}
                {cohort && cohort.reviewer_visibility !== "live" ? `, shown ${VIS[cohort.reviewer_visibility]}` : ""}
              </div>
            </div>
            <div className="no-print" style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
              <Seg label="Compare with" value={vs} onChange={setVs} options={[{ value: "fund", label: "Against the real fund" }, { value: "benchmark", label: "Against the index" }]} />
              <Link className="btn" to={`/compliance/${cid}`}>Compliance{comp.data ? ` (${comp.data.counts.pending} waiting)` : ""}</Link>
              <button type="button" className="btn" onClick={() => { setDlErr(null); download(`/cohorts/${cid}/export.csv?vs=${vs}&rank_by=${rankBy}`, `leaderboard-${d.as_of ?? ""}-vs-${vs}.csv`).catch(setDlErr); }}>Export CSV</button>
              <Link className="btn btn-primary" to={`/report/${cid}`}>Board report</Link>
            </div>
          </div>
          <div className="kpis">
            <Kpi label={`Ahead of ${vs === "fund" ? "the real fund" : "the index"}`} value={`${d.beating_comparison} of ${d.participants}`} sub={`${d.clearly_ahead} clearly ahead, ${d.clearly_behind} clearly behind (90%)`} subClass="muted" />
            <Kpi label="Median excess return" value={pp(median, 2)} sub="Annualised, after costs and TER" subClass={tone(median)} />
            <Kpi label="Real fund return" value={fund ? pct(fund.total_return, 2, true) : "—"} sub={fund ? `Sharpe ${ratio(fund.sharpe)}` : undefined} subClass="muted" />
            <Kpi label="Best information ratio" value={shadow.length ? ratio(Math.max(...shadow.map((r) => r.information_ratio))) : "—"} sub={shadow.length ? shadow.reduce((a, b) => (b.information_ratio > a.information_ratio ? b : a)).code : undefined} subClass="muted" />
            <Kpi label="Fund net assets" value={fund?.net_assets ? crore(fund.net_assets, 0) : "—"} sub="Every shadow mirrors these flows" subClass="muted" />
            <Kpi label="Open breaches" value={shadow.reduce((t, r) => t + r.open_breaches, 0)} sub={`${shadow.reduce((t, r) => t + r.breaches, 0)} in total`} subClass="muted" />
          </div>
        </div>
      </section>
      <main className="page">
        {dlErr ? <ErrorBox error={dlErr} /> : null}
        <div className="grid">
          <Panel className="s7" title="Growth since the start" sub="Every shadow portfolio, rebased. Blue is the portfolio in focus, orange the real fund, dashed the index.">
            <div className="legend">
              <span><span className="sw" style={{ background: YOU }} />{focusRow?.code ?? "In focus"}</span>
              <span><span className="sw" style={{ background: FUND }} />Real fund</span>
              <span><span className="sw" style={{ background: OTHER }} />Other participants</span>
              <span><svg width="14" height="4" aria-hidden="true"><line x1="0" y1="2" x2="14" y2="2" stroke={BENCH} strokeWidth="2" strokeDasharray="3 2" /></svg>{series.data?.labels.benchmark ?? "Benchmark"}</span>
            </div>
            {series.data ? <NavChart s={series.data} focus={focusId} /> : series.error ? <ErrorBox error={series.error} /> : <Skeleton height={300} />}
            <h3 style={{ fontSize: 13, margin: "18px 0 0" }}>Risk and return</h3>
            <div className="small muted">Annualised. Select a point to see why that portfolio is ahead or behind.</div>
            <Scatter rows={rows} focus={focusId} onFocus={setFocus} />
          </Panel>
          {focusRow ? <Focus row={focusRow} cohortVis={cohort?.reviewer_visibility ?? "live"} /> : <Panel className="s5"><div className="empty">No shadow portfolios yet.</div></Panel>}
          <Panel flush className="s12" title="Leaderboard" sub={`Ranked by ${RANK_LABEL[d.rank_by].toLowerCase()}${d.rank_by === "return" ? " since the start" : ""}. Excess return is annualised against ${d.comparison_label}; the 90% range comes from a block bootstrap of daily returns. Select a row to focus.`}
            right={<Seg<RankBy> label="Rank by" value={rankBy} onChange={setRankBy} options={(Object.keys(RANK_LABEL) as RankBy[]).map((k) => ({ value: k, label: RANK_LABEL[k] }))} />}>
            <SortTable key={rankBy} rows={rows} cols={cols} rowKey={(r) => r.portfolio_id} initial={{ key: "rank", dir: 1 }} selected={focusId} onRowClick={(r) => r.kind === "shadow" && setFocus(r.portfolio_id)} minWidth={1320} caption="Leaderboard" />
            <div className="small muted" style={{ padding: "10px 16px" }}>
              {plain(shadow[0]?.sessions ?? 0, 0)} sessions. Returns are for the Direct plan after TER and trading costs. Active share is how much of the portfolio differs from the real fund today (0% a copy, 100% nothing in common). Names are shown only to leadership and compliance.
            </div>
          </Panel>
          <Breaches cid={cid} />
        </div>
      </main>
    </>
  );
}
