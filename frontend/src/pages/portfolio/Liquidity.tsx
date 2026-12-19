import { useMemo } from "react";
import { useLiquidity } from "../../api/hooks";
import type { Overview } from "../../api/types";
import { AXIS, EChart, TOOLTIP } from "../../components/EChart";
import { ErrorBox, Loading, Panel } from "../../components/ui";
import { cr, crore, date, num, pct, plain } from "../../lib/format";
import { C } from "../../lib/theme";

const KIND: Record<string, string> = { dividend: "Dividend", split: "Split", bonus: "Bonus", distribution: "Distribution" };

export function LiquidityTab({ pid, o }: { pid: string; o: Overview }) {
  const q = useLiquidity(pid);
  const floorPct = 0.03;
  const ladderOpt = useMemo(() => {
    const L = q.data?.ladder ?? [];
    const na = num(q.data?.net_assets);
    const floor = (na * floorPct) / 1e7;
    const vals = L.map((r) => num(r.closing) / 1e7);
    return {
      grid: { left: 56, right: 16, top: 16, bottom: 28 },
      tooltip: { ...TOOLTIP, valueFormatter: (v: number) => `₹${plain(v, 1)} Cr` },
      xAxis: { type: "category", data: L.map((r, i) => (i === 0 ? `Today, ${date(r.day, false)}` : `T+${i}, ${date(r.day, false)}`)), ...AXIS },
      yAxis: { type: "value", ...AXIS, max: (v: { max: number }) => Math.ceil((Math.max(v.max, floor) * 1.12) / 100) * 100, axisLabel: { ...AXIS.axisLabel, formatter: (v: number) => plain(v, 0) } },
      series: [
        {
          type: "bar",
          name: "Liquid assets",
          data: vals.map((v) => ({ value: +v.toFixed(1), itemStyle: { color: v < floor ? C.bad : C.you, borderRadius: [4, 4, 0, 0] } })),
          barMaxWidth: 84,
          label: { show: true, position: "top", color: C.ink, fontWeight: 600, formatter: (p: { value: number }) => plain(p.value, 0) },
          markLine: {
            symbol: "none",
            silent: true,
            lineStyle: { color: C.warn, type: [5, 4], width: 1.5 },
            label: { show: false },
            data: [{ yAxis: +floor.toFixed(1) }],
          },
        },
      ],
    };
  }, [q.data]);

  const flowOpt = useMemo(() => {
    const F = q.data?.flows ?? [];
    return {
      grid: { left: 48, right: 8, top: 12, bottom: 28 },
      tooltip: { ...TOOLTIP, valueFormatter: (v: number) => `₹${plain(Math.abs(v), 1)} Cr` },
      xAxis: { type: "category", data: F.map((f) => f.date), ...AXIS, axisLabel: { ...AXIS.axisLabel, formatter: (v: string) => date(v, false), hideOverlap: true } },
      yAxis: { type: "value", ...AXIS, axisLabel: { ...AXIS.axisLabel, formatter: (v: number) => plain(v, 0) } },
      series: [
        { name: "Subscriptions", type: "bar", stack: "f", data: F.map((f) => +(num(f.inflow) / 1e7).toFixed(2)), itemStyle: { color: C.good } },
        { name: "Redemptions", type: "bar", stack: "f", data: F.map((f) => -(num(f.outflow) / 1e7).toFixed(2)), itemStyle: { color: C.bad } },
      ],
    };
  }, [q.data]);

  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <ErrorBox error={q.error} />;
  const d = q.data;
  const na = num(d.net_assets);
  const liquid = num(d.liquid_assets);
  const inflow = d.flows.reduce((a, f) => a + num(f.inflow), 0);
  const outflow = d.flows.reduce((a, f) => a + num(f.outflow), 0);
  const worst3 = Math.max(0, ...d.flows.slice(2).map((_, i) => d.flows.slice(i, i + 3).reduce((a, f) => a + num(f.outflow) - num(f.inflow), 0)));
  const d25 = num(d.stress.days_25), d50 = num(d.stress.days_50);
  return (
    <div className="grid">
      <Panel className="s7" title="Liquidity ladder, T to T+3" sub={`₹ Cr, dashed line = 3% floor (₹${plain(num(d.net_assets) * floorPct / 1e7, 0)} Cr)`} info="Cash and money market (TREPS, T-bills, CP, CD) after known settlements of trades, unit flows, coupons and maturities.">
        <EChart option={ladderOpt} height={250} label={`Liquid assets over the next four sessions, against a floor of ${crore(na * floorPct, 0)}`} />
        <div className="scroll-x" style={{ margin: "12px -18px -18px" }}>
          <table className="t">
            <thead><tr><th scope="col">Day</th><th scope="col">Opening</th><th scope="col">Unit flows</th><th scope="col">Trades</th><th scope="col">Income</th><th scope="col">Closing</th></tr></thead>
            <tbody>
              {d.ladder.map((r, i) => (
                <tr key={r.day}>
                  <th scope="row">{i === 0 ? "Today" : `T+${i}`}, {date(r.day, false)}</th>
                  <td className="n">{cr(r.opening)}</td>
                  <td className={`n ${num(r.unit_flows) < 0 ? "neg" : ""}`}>{cr(r.unit_flows)}</td>
                  <td className={`n ${num(r.trade_settlement) < 0 ? "neg" : ""}`}>{cr(r.trade_settlement)}</td>
                  <td className="n">{cr(r.income_and_maturities)}</td>
                  <td className="n" style={{ fontWeight: 600 }}>{cr(r.closing)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
      <Panel className="s5" title="Redemption stress test" info="AMFI method: sell a pro-rata slice at 20% of each stock's three-month average volume, leaving out the least liquid 20%.">
        <div style={{ display: "grid", gridTemplateColumns: "repeat(2,minmax(0,1fr))", gap: 16, marginTop: 16 }}>
          <div><div className="kpi-label">Days to sell 25%</div><div className="kpi-value n">{plain(d25, 1)}</div></div>
          <div><div className="kpi-label">Days to sell 50%</div><div className="kpi-value n">{plain(d50, 1)}</div></div>
          <div><div className="kpi-label">Worst 3-day net outflow</div><div className="kpi-value n">{worst3 > 0 ? pct(na ? worst3 / na : 0, 2) : "None"}</div>{worst3 <= 0 && <div className="kpi-sub">money in beat money out every time</div>}</div>
          <div><div className="kpi-label">Liquid assets</div><div className="kpi-value n">{pct(na ? liquid / na : 0, 1)}</div></div>
        </div>
        <div className={`note ${d50 <= 5 ? "note-good" : "note-warn"}`}>
          {d50 <= 5
            ? `Half the portfolio could be sold within ${plain(Math.ceil(d50), 0)} trading days at normal volumes.`
            : `Selling half the portfolio would take about ${plain(Math.ceil(d50), 0)} trading days at normal volumes. The largest and least-traded holdings set the pace.`}
        </div>
        <div className="small muted" style={{ marginTop: 10 }}>Margin blocked {crore(d.margin_required, 1)}, excluded tail {pct(num(d.stress.excluded_weight), 1)}</div>
      </Panel>
      <Panel className="s7" title="Unit flows, 30 sessions" sub={`In ${crore(inflow, 0)}, out ${crore(outflow, 0)}`} info="Mirrored from the real fund as a share of its AUM, applied at the cut-off.">
        <EChart option={flowOpt} height={240} label={`Subscriptions of ${crore(inflow, 0)} and redemptions of ${crore(outflow, 0)} over the last 30 sessions`} />
      </Panel>
      <Panel className="s5" flush title="Corporate actions" sub="−30 to +60 days">
        {d.corporate_actions.length === 0 ? (
          <div className="empty">No dividends, splits or bonuses on your holdings in this window.</div>
        ) : (
          <div>
            {d.corporate_actions.map((a) => (
              <div key={`${a.instrument_id}-${a.kind}-${a.ex_date}`} className="row" style={{ gridTemplateColumns: "56px minmax(0,1fr) auto", padding: "10px 16px" }}>
                <div><div className="n" style={{ fontSize: 17, fontWeight: 600, lineHeight: 1.1 }}>{a.ex_date.slice(8, 10)}</div><div className="small muted">{date(a.ex_date, false).split(" ")[1]}</div></div>
                <div style={{ minWidth: 0 }}><div style={{ fontWeight: 500 }}>{a.name}</div><div className="small muted">{KIND[a.kind] ?? a.kind}{a.pay_date ? `, paid ${date(a.pay_date)}` : ""}{a.note ? `. ${a.note}` : ""}</div></div>
                <span className="n" style={{ fontWeight: 600 }}>{a.kind === "dividend" || a.kind === "distribution" ? `₹${plain(a.value, 2)} a unit` : `${plain(a.value, 0)} for 1`}</span>
              </div>
            ))}
          </div>
        )}
      </Panel>
      <div className="s12 small muted">NAV of {date(o.as_of)}. Liquid assets are cash and money market holdings (TREPS, T-bills, CP, CD), less net payables.</div>
    </div>
  );
}
