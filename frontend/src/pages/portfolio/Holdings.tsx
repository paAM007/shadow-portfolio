import { useMemo, useState } from "react";
import { useHoldings } from "../../api/hooks";
import type { HoldingRow } from "../../api/types";
import { type Col, SortTable } from "../../components/SortTable";
import { ErrorBox, Loading, Panel } from "../../components/ui";
import { BUCKET_LABEL, CLASS_LABEL, cr, date, num, pct, pp, tone } from "../../lib/format";

const BUCKET_OF: Record<string, string> = {
  equity: "domestic_equity", overseas_equity: "overseas_equity", reit: "reits_invits", invit: "reits_invits",
  gsec: "debt", sdl: "debt", corporate_bond: "debt", tbill: "money_market", cp: "money_market", cd: "money_market",
  treps: "money_market", index_future: "derivatives", stock_future: "derivatives", index_option: "derivatives", stock_option: "derivatives",
};
const ORDER = ["domestic_equity", "overseas_equity", "debt", "money_market", "reits_invits", "derivatives"];
const value = (r: HoldingRow) => num(r.market_value ?? 0) + num(r.accrued ?? 0);
const cap = (s?: string | null) => (s ? s[0]!.toUpperCase() + s.slice(1) : "—");

function columns(bucket: string, compared: boolean): Col<HoldingRow>[] {
  const name: Col<HoldingRow> = { key: "name", label: "Name", value: (r) => r.name ?? r.id, render: (r) => <span title={r.id}>{r.name ?? r.id}{r.stale && <span className="tag tag-warn" style={{ marginLeft: 6 }}>Stale price</span>}</span>, width: "26%" };
  const mv: Col<HoldingRow> = { key: "mv", label: "₹ Cr", value, render: (r) => cr(value(r), 1) };
  const w: Col<HoldingRow> = { key: "w", label: "% NAV", value: (r) => r.weight, render: (r) => <b>{pct(r.weight, 2)}</b> };
  const fund: Col<HoldingRow>[] = compared
    ? [
        { key: "fw", label: "Fund", value: (r) => r.fund_weight ?? 0, render: (r) => <span className="muted">{pct(r.fund_weight ?? 0, 2)}</span> },
        { key: "aw", label: "Active", value: (r) => r.weight - (r.fund_weight ?? 0), render: (r) => pp(r.weight - (r.fund_weight ?? 0), 2), className: (r) => tone(r.weight - (r.fund_weight ?? 0)) },
      ]
    : [];
  const unreal: Col<HoldingRow> = { key: "u", label: "Unrealised ₹ Cr", value: (r) => num(r.unrealised ?? 0), render: (r) => cr(r.unrealised ?? 0, 2), className: (r) => tone(num(r.unrealised ?? 0)) };
  const left = (key: string, label: string, f: (r: HoldingRow) => string): Col<HoldingRow> => ({ key, label, value: f, render: f, align: "left" });
  switch (bucket) {
    case "domestic_equity":
      return [name, left("sector", "Sector", (r) => r.sector ?? "Unclassified"), left("cap", "Size", (r) => cap(r.market_cap)), mv, w, ...fund, unreal];
    case "overseas_equity":
      return [name, left("ccy", "Currency", (r) => r.currency ?? "—"), mv, w, ...fund, unreal];
    case "debt":
    case "money_market":
      return [name, left("type", "Type", (r) => CLASS_LABEL[r.asset_class ?? ""] ?? "—"), left("rating", "Rating", (r) => r.rating ?? (r.asset_class === "gsec" || r.asset_class === "sdl" || r.asset_class === "tbill" ? "SOV" : "—")), { key: "mat", label: "Maturity", value: (r) => r.maturity ?? "", render: (r) => (r.maturity ? date(r.maturity) : "Overnight") }, mv, w, ...fund];
    case "reits_invits":
      return [name, left("type", "Type", (r) => CLASS_LABEL[r.asset_class ?? ""] ?? "—"), mv, w, ...fund, unreal];
    default:
      return [
        name,
        left("purpose", "Purpose", (r) => (r.purpose ?? "—").replace("_", " ")),
        left("pos", "Position", (r) => (num(r.quantity) < 0 ? "Short" : "Long")),
        { key: "exp", label: "Exposure ₹ Cr", value: (r) => num(r.exposure ?? 0), render: (r) => cr(r.exposure ?? 0, 1) },
        w,
        { key: "expiry", label: "Expiry", value: (r) => r.expiry ?? "", render: (r) => date(r.expiry) },
        unreal,
      ];
  }
}

export function HoldingsTab({ pid }: { pid: string }) {
  const q = useHoldings(pid);
  const groups = useMemo(() => {
    const g: Record<string, HoldingRow[]> = {};
    for (const r of q.data?.rows ?? []) (g[BUCKET_OF[r.asset_class ?? ""] ?? "domestic_equity"] ??= []).push(r);
    return g;
  }, [q.data]);
  const [bucket, setBucket] = useState("domestic_equity");
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <ErrorBox error={q.error} />;
  const rows = groups[bucket] ?? [];
  const total = rows.reduce((a, r) => a + value(r), 0);
  const weight = rows.reduce((a, r) => a + r.weight, 0);
  const present = ORDER.filter((b) => groups[b]?.length);
  return (
    <div className="grid">
      <aside className="panel s3" style={{ padding: 8, alignSelf: "start" }} aria-label="Asset classes">
        <div className="small muted" style={{ padding: "8px 10px 6px" }}>Asset classes</div>
        {present.map((b) => {
          const w = (groups[b] ?? []).reduce((a, r) => a + r.weight, 0);
          return (
            <button key={b} type="button" aria-pressed={b === bucket} onClick={() => setBucket(b)} style={{ display: "block", width: "100%", textAlign: "left", border: "none", borderRadius: 8, padding: "10px", background: b === bucket ? "#EEF5FD" : "transparent", fontWeight: b === bucket ? 600 : 500, color: "var(--ink)" }}>
              <span style={{ display: "flex", justifyContent: "space-between", gap: 8 }}><span>{BUCKET_LABEL[b]}</span><span className="n">{pct(w, 1)}</span></span>
              <span style={{ display: "block", marginTop: 6, height: 4, borderRadius: 2, background: "var(--line-soft)", position: "relative" }}>
                <span style={{ position: "absolute", inset: 0, width: `${Math.min(100, Math.abs(w) * 100)}%`, background: b === "derivatives" ? "var(--faint)" : "var(--you)", borderRadius: 2 }} />
              </span>
            </button>
          );
        })}
      </aside>
      <Panel className="s9" flush>
        <div style={{ display: "flex", flexWrap: "wrap", gap: "8px 32px", padding: 16, borderBottom: "1px solid var(--line-soft)" }}>
          <div><div className="kpi-label">Holdings</div><div className="n" style={{ fontSize: 17, fontWeight: 600 }}>{rows.length}</div></div>
          <div><div className="kpi-label">{bucket === "derivatives" ? "Net exposure" : "Value"}</div><div className="n" style={{ fontSize: 17, fontWeight: 600 }}>{bucket === "derivatives" ? cr(rows.reduce((a, r) => a + num(r.exposure ?? 0), 0), 1) : cr(total, 1)} Cr</div></div>
          <div><div className="kpi-label">% of net assets</div><div className="n" style={{ fontSize: 17, fontWeight: 600 }}>{pct(weight, 1)}</div></div>
          <div><div className="kpi-label">As of</div><div className="n" style={{ fontSize: 17, fontWeight: 600 }}>{date(q.data.as_of)}</div></div>
        </div>
        <SortTable rows={rows} cols={columns(bucket, q.data.compared)} rowKey={(r) => r.id} initial={{ key: "w", dir: -1 }} caption={`${BUCKET_LABEL[bucket]} holdings`} />
        <div className="small muted" style={{ padding: "10px 16px 14px" }}>
          {q.data.compared ? "Active weight is your weight minus the real fund's, in percentage points. " : ""}
          Select a column heading to sort.
        </div>
      </Panel>
    </div>
  );
}
