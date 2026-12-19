import { useMemo, useState } from "react";
import { useLimits, useSeries } from "../../api/hooks";
import type { Breach, Overview, RuleRow, Series } from "../../api/types";
import { AXIS, EChart, TOOLTIP } from "../../components/EChart";
import { DivergingBar, ErrorBox, Panel, Seg, Skeleton, StatusDot } from "../../components/ui";
import { BUCKET_LABEL, cr, date, money, num, pct, pp } from "../../lib/format";
import { ReviewTag } from "../Compliance";

type Range = "1M" | "3M" | "6M" | "Start";
const RANGE_DAYS: Record<Range, number | null> = { "1M": 31, "3M": 92, "6M": 183, Start: null };

export function rebase(values: number[], from: number): number[] {
  const b = values[from];
  return values.slice(from).map((v) => (b && Number.isFinite(v) ? v / b - 1 : NaN));
}

function PerformanceChart({ s }: { s: Series }) {
  const [range, setRange] = useState<Range>("Start");
  const option = useMemo(() => {
    const days = RANGE_DAYS[range];
    let from = 0;
    if (days != null && s.dates.length) {
      const cutoff = Date.parse(s.dates[s.dates.length - 1]!) - days * 864e5;
      from = Math.max(0, s.dates.findIndex((d) => Date.parse(d) >= cutoff));
    }
    const x = s.dates.slice(from);
    const you = rebase(s.you, from), fund = rebase(s.fund, from), bench = rebase(s.benchmark, from);
    const lo = you.map((v, i) => Math.min(v, fund[i] ?? v));
    const gap = you.map((v, i) => Math.abs(v - (fund[i] ?? v)));
    const p = (v: number) => (Number.isFinite(v) ? +(v * 100).toFixed(3) : null);
    return {
      grid: { left: 48, right: 16, top: 12, bottom: 28 },
      tooltip: {
        ...TOOLTIP,
        formatter: (ps: { dataIndex: number }[]) => {
          const i = ps[0]?.dataIndex ?? 0;
          const row = (label: string, color: string, v: number | undefined, dash = false) =>
            `<div style="display:flex;justify-content:space-between;gap:16px"><span><span style="display:inline-block;width:10px;height:2px;margin-right:6px;vertical-align:middle;background:${dash ? "none" : color};border-top:${dash ? `2px dashed ${color}` : "none"}"></span>${label}</span><b>${pct(v ?? NaN, 2, true)}</b></div>`;
          return `<div style="font-weight:600;margin-bottom:6px">${date(x[i])}</div>${row("You", "#257DE0", you[i])}${row("Real fund", "#E76624", fund[i])}${row(s.labels.benchmark, "#7D879B", bench[i], true)}<div style="display:flex;justify-content:space-between;gap:16px;border-top:1px solid #EEF1F5;margin-top:6px;padding-top:6px"><span>Gap to fund</span><b>${pp((you[i] ?? 0) - (fund[i] ?? 0), 2)}</b></div>`;
        },
      },
      xAxis: { type: "category", data: x, boundaryGap: false, ...AXIS, splitLine: { show: false }, axisLabel: { ...AXIS.axisLabel, formatter: (v: string) => date(v, false), hideOverlap: true } },
      yAxis: { type: "value", ...AXIS, axisLabel: { ...AXIS.axisLabel, formatter: (v: number) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v)}%` }, scale: true },
      series: [
        // The band between you and the fund: an invisible base line at the lower of the two, plus the gap stacked on it.
        // stackStrategy "all" stacks negative values too; the default only stacks same-sign values, which broke the band below zero.
        { type: "line", data: lo.map(p), stack: "gap", stackStrategy: "all", symbol: "none", lineStyle: { opacity: 0 }, silent: true, tooltip: { show: false } },
        { type: "line", data: gap.map(p), stack: "gap", stackStrategy: "all", symbol: "none", lineStyle: { opacity: 0 }, areaStyle: { color: "rgba(37,125,224,.13)" }, silent: true },
        { name: s.labels.benchmark, type: "line", data: bench.map(p), symbol: "none", lineStyle: { color: "#7D879B", width: 1.6, type: [4, 3] } },
        { name: "Real fund", type: "line", data: fund.map(p), symbol: "none", lineStyle: { color: "#E76624", width: 2 } },
        { name: "You", type: "line", data: you.map(p), symbol: "none", lineStyle: { color: "#257DE0", width: 2.4 } },
      ],
    };
  }, [s, range]);
  const last = s.you.length - 1;
  const aria = `Since the start your portfolio returned ${pct(rebase(s.you, 0)[last] ?? NaN, 1, true)}, the real fund ${pct(rebase(s.fund, 0)[last] ?? NaN, 1, true)} and the ${s.labels.benchmark} ${pct(rebase(s.benchmark, 0)[last] ?? NaN, 1, true)}.`;
  return (
    <Panel
      className="s8"
      title="Performance against the real fund"
      sub="Direct plan, after TER and trading costs. Rebased to the start of the period."
      right={<Seg label="Period" value={range} onChange={setRange} options={(["1M", "3M", "6M", "Start"] as Range[]).map((r) => ({ value: r, label: r === "Start" ? "Since start" : r }))} />}
    >
      <div className="legend">
        <span><span className="sw" style={{ background: "var(--you)" }} />You</span>
        <span><span className="sw" style={{ background: "var(--fund)" }} />Real fund</span>
        <span><svg width="14" height="4" aria-hidden="true"><line x1="0" y1="2" x2="14" y2="2" stroke="#7D879B" strokeWidth="2" strokeDasharray="3 2" /></svg>{s.labels.benchmark}</span>
        <span><span className="sw" style={{ height: 10, background: "rgba(37,125,224,.14)" }} />Gap to the real fund</span>
      </div>
      <EChart option={option} height={300} label={aria} />
    </Panel>
  );
}

function AssetMix({ o }: { o: Overview }) {
  const na = num(o.net_assets);
  const rows = Object.keys(BUCKET_LABEL)
    .map((k) => ({ k, you: na ? num(o.buckets[k] ?? 0) / na : 0, fund: o.fund_mix?.buckets[k] ?? null }))
    .filter((r) => Math.abs(r.you) > 1e-6 || (r.fund ?? 0) > 1e-6);
  const max = Math.max(0.01, ...rows.map((r) => Math.abs(r.you - (r.fund ?? r.you))));
  return (
    <Panel className="s4" title="Asset mix" sub={o.fund_mix ? `% of net assets. The real fund's mix is estimated for ${date(o.fund_mix.as_of)} from its ${o.fund_mix.disclosure ? `${date(o.fund_mix.disclosure)} ` : ""}portfolio disclosure, moved with market prices.` : "% of net assets"}>
      <table className="t" style={{ marginTop: 10 }}>
        <thead>
          <tr><th scope="col">Asset class</th><th scope="col">You</th>{o.fund_mix && <><th scope="col">Fund</th><th scope="col" style={{ width: "34%", textAlign: "center" }}>Under or over</th></>}</tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.k}>
              <th scope="row">{BUCKET_LABEL[r.k]}</th>
              <td className="n" style={{ fontWeight: 600 }}>{pct(r.you, 1)}</td>
              {o.fund_mix && (
                <>
                  <td className="n muted">{r.fund == null ? "—" : pct(r.fund, 1)}</td>
                  <td title={pp(r.you - (r.fund ?? 0))}>
                    <DivergingBar value={r.you - (r.fund ?? 0)} max={max} color={r.you >= (r.fund ?? 0) ? "var(--you)" : "#9DB9DB"} />
                  </td>
                </>
              )}
            </tr>
          ))}
        </tbody>
      </table>
      <div className="small muted" style={{ marginTop: 10, lineHeight: 1.5 }}>
        Derivatives show net exposure; a short index future appears as a negative weight.
      </div>
    </Panel>
  );
}

function ruleText(r: RuleRow) {
  const lim = pct(r.limit, 1);
  return `${r.direction === "max" ? "At most" : "At least"} ${lim}${r.subject ? ` · ${r.subject}` : ""} · ${r.source.toLowerCase() === "house" ? "House limit" : "SEBI"}`;
}

export function LimitRows({ rules, all }: { rules: RuleRow[]; all: boolean }) {
  const scored = rules
    .map((r) => {
      const v = num(r.value), l = num(r.limit);
      const use = r.direction === "max" ? (l > 0 ? v / l : 0) : v > 0 ? l / v : 2;
      return { r, v, l, use };
    })
    .sort((a, b) => (b.r.status === "breach" ? 1 : 0) - (a.r.status === "breach" ? 1 : 0) || b.use - a.use);
  const shown = all ? scored : scored.slice(0, 10);
  return (
    <div style={{ marginTop: 8 }}>
      {shown.map(({ r, v, l }) => {
        const scale = Math.max(l * 1.3, v * 1.05, 1e-9);
        const color = r.status === "breach" ? "var(--bad)" : r.status === "warn" ? "var(--warn)" : "var(--you)";
        return (
          <div key={r.id} className="row" style={{ gridTemplateColumns: "22px minmax(0,1fr) 150px 64px", padding: "8px 16px" }}>
            <StatusDot status={r.status} />
            <div style={{ minWidth: 0 }}>
              <div style={{ fontSize: 13, fontWeight: 500 }}>{r.name}</div>
              <div className="small muted" title={r.citation}>{ruleText(r)}</div>
            </div>
            <div className="track" aria-hidden="true">
              <span className="fill" style={{ width: `${Math.min(100, (100 * Math.max(0, v)) / scale)}%`, background: color }} />
              <span className="tick" style={{ left: `${(100 * l) / scale}%` }} />
            </div>
            <span className="n" style={{ textAlign: "right", fontWeight: 600, color: r.status === "breach" ? "var(--bad)" : undefined }}>{pct(v, 1)}</span>
          </div>
        );
      })}
    </div>
  );
}

function BreachList({ breaches }: { breaches: Breach[] }) {
  const recent = breaches.filter((b) => !b.closed_on).concat(breaches.filter((b) => b.closed_on).slice(0, 3));
  if (recent.length === 0) return null;
  return (
    <div style={{ borderTop: "1px solid var(--line)", padding: "12px 16px" }}>
      <h3 style={{ fontSize: 13, margin: 0 }}>Breaches</h3>
      {recent.map((b) => (
        <div key={b.id} className="row" style={{ gridTemplateColumns: "minmax(0,1fr) auto", padding: "8px 0" }}>
          <div style={{ minWidth: 0 }}>
            <div style={{ fontSize: 13, fontWeight: 500 }}>{b.rule_name}{b.subject ? <span className="muted"> · {b.subject}</span> : null}</div>
            <div className="small muted">
              Worst {pct(b.worst_value, 2)} against {pct(b.limit, 2)} · opened {date(b.opened_on)} · {b.closed_on ? `cured ${date(b.closed_on)}` : `cure by ${date(b.cure_by)}`}
            </div>
          </div>
          <span style={{ display: "flex", gap: 6, flexWrap: "wrap", justifyContent: "flex-end" }}>
            {!b.closed_on && <span className="tag tag-bad">Open</span>}
            <ReviewTag brief={b.compliance} />
          </span>
        </div>
      ))}
    </div>
  );
}

function Limits({ pid }: { pid: string }) {
  const q = useLimits(pid);
  const [all, setAll] = useState(false);
  return (
    <Panel className="s7" flush title="Investment limits" sub="Checked before every order and at each NAV. The black tick marks the limit." right={q.data && <button type="button" className="btn" onClick={() => setAll(!all)}>{all ? "Show the closest 10" : `Show all ${q.data.rules.length}`}</button>}>
      {q.error ? <ErrorBox error={q.error} /> : q.data ? <><LimitRows rules={q.data.rules} all={all} /><BreachList breaches={q.data.breaches} /></> : <Skeleton height={300} />}
    </Panel>
  );
}

const BUILD_UP: [string, string][] = [
  ["investments", "Investments at market value"],
  ["cash", "Cash at bank"],
  ["accrued_interest", "Interest accrued"],
  ["receivable_income", "Dividends and coupons receivable"],
  ["receivable_sales", "Receivable for sales"],
  ["receivable_subscriptions", "Receivable for subscriptions"],
  ["futures_mtm", "Futures margin, marked to market"],
  ["payable_purchases", "Payable for purchases"],
  ["payable_redemptions", "Payable for redemptions"],
  ["accrued_expenses", "Expenses accrued (TER)"],
];

function NavBuildUp({ o }: { o: Overview }) {
  const plan = o.plans[o.primary_plan];
  const others = Object.entries(o.plans).filter(([k]) => k !== o.primary_plan);
  return (
    <Panel className="s5" title="How the NAV is struck" sub={`₹ crore, ${date(o.as_of)} close`}>
      <table className="t" style={{ marginTop: 10 }}>
        <thead><tr><th scope="col" style={{ width: "70%" }}>Line item</th><th scope="col">₹ Cr</th></tr></thead>
        <tbody>
          {BUILD_UP.filter(([k]) => Math.abs(num(o.build_up[k] ?? 0)) >= 1e4).map(([k, label]) => {
            const raw = num(o.build_up[k]);
            const v = k.startsWith("payable") || k === "accrued_expenses" ? -raw : raw;
            return (
              <tr key={k}>
                <th scope="row" style={{ fontWeight: 400 }}>{label}</th>
                <td className={`n ${v < 0 ? "neg" : ""}`}>{cr(v, 1)}</td>
              </tr>
            );
          })}
        </tbody>
        <tfoot><tr><th scope="row">Net assets</th><td className="n">{cr(o.net_assets, 1)}</td></tr></tfoot>
      </table>
      {plan && (
        <div className="note note-info" style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 12 }}>
          <span>{o.primary_plan[0]!.toUpperCase() + o.primary_plan.slice(1)} plan: {cr(plan.net_assets, 1)} Cr over {cr(plan.units, 2)} Cr units</span>
          <span className="n" style={{ fontSize: 20, fontWeight: 600, color: "var(--ink)" }}>{money(plan.nav, 4)}</span>
        </div>
      )}
      <div className="small muted" style={{ marginTop: 10, lineHeight: 1.5 }}>
        {others.map(([k, p]) => `${k[0]!.toUpperCase() + k.slice(1)} plan ${money(p.nav, 4)} (TER ${pct(p.ter, 2)}). `)}
        Plans share one pool of assets; each NAV differs only by its expense ratio. Equities at exchange close, debt
        and money market at valuation prices, futures at settlement price.
      </div>
    </Panel>
  );
}

export function OverviewTab({ pid, o }: { pid: string; o: Overview }) {
  const s = useSeries(pid);
  return (
    <div className="grid">
      {s.data ? <PerformanceChart s={s.data} /> : <div className="s8">{s.error ? <ErrorBox error={s.error} /> : <Skeleton height={380} />}</div>}
      <AssetMix o={o} />
      <Limits pid={pid} />
      <NavBuildUp o={o} />
    </div>
  );
}
