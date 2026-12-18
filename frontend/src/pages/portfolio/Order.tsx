import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useMemo, useState } from "react";
import { ApiError, api, post } from "../../api/client";
import { useHoldings, useOrders } from "../../api/hooks";
import type { CheckLine, Instrument, OrderCheck, OrderRow, Overview } from "../../api/types";
import { ErrorBox, Panel, Seg, StatusDot } from "../../components/ui";
import { CLASS_LABEL, HORIZON_LABEL, date, num, pct, plain, rupees } from "../../lib/format";

const DERIVATIVES = new Set(["index_future", "stock_future", "index_option", "stock_option"]);
const MIN_THESIS = 40;
const MIN_EXIT = 15;
const COST_LABEL: Record<string, string> = {
  brokerage: "Brokerage",
  stt: "Securities transaction tax",
  exchange: "Exchange charges",
  sebi_fee: "SEBI turnover fee",
  stamp_duty: "Stamp duty",
  gst: "GST",
  fx: "Currency conversion",
};
const PURPOSE: { value: string; label: string; hint: string }[] = [
  { value: "hedge", label: "Hedge", hint: "Reduces market exposure. Short futures or long puts against holdings." },
  { value: "covered_call", label: "Covered call", hint: "Sell calls against shares you hold. Up to 15% of equity and 30% of a stock's shares." },
  { value: "exposure", label: "Exposure", hint: "Adds market exposure. Counts towards the 100% gross exposure limit." },
];

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

interface PreviewOut { trade_date: string; check: OrderCheck }
interface PlaceOut { order_id: string; journal_id: string; trade_date: string; journal_hash: string }

function problemsOf(err: unknown): { message: string; problems: string[]; check: OrderCheck | null } | null {
  if (!(err instanceof ApiError)) return null;
  const d = err.detail as { problems?: unknown; check?: unknown } | null;
  return {
    message: err.message,
    problems: Array.isArray(d?.problems) ? (d.problems as string[]) : [],
    check: d && typeof d === "object" && d.check ? (d.check as OrderCheck) : null,
  };
}

function InstrumentPicker({ value, onChange }: { value: Instrument | null; onChange: (i: Instrument | null) => void }) {
  const id = useId();
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const q = useDebounced(text.trim(), 200);
  const res = useQuery({
    queryKey: ["instruments", q],
    queryFn: () => api<Instrument[]>(`/instruments?limit=12&q=${encodeURIComponent(q)}`),
    enabled: q.length >= 2,
    staleTime: 60_000,
  });
  const list = q.length >= 2 ? res.data ?? [] : [];
  const pick = (i: Instrument) => {
    onChange(i);
    setText("");
    setOpen(false);
  };
  if (value) {
    return (
      <div className="field" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
        <span style={{ minWidth: 0 }}>
          <b>{value.name}</b>
          <span className="small muted"> · {value.symbol} · {CLASS_LABEL[value.asset_class] ?? value.asset_class}{value.last_price != null ? ` · last ₹${plain(value.last_price, 2)}` : ""}</span>
        </span>
        <button type="button" className="linkbtn" onClick={() => onChange(null)}>Change</button>
      </div>
    );
  }
  return (
    <div style={{ position: "relative" }}>
      <input
        id={`${id}-q`}
        className="field"
        role="combobox"
        aria-expanded={open && list.length > 0}
        aria-controls={`${id}-list`}
        aria-autocomplete="list"
        aria-activedescendant={open && list[active] ? `${id}-o${active}` : undefined}
        autoComplete="off"
        placeholder="Search by name, symbol or ISIN: stock, bond, T-bill, REIT, future"
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          setOpen(true);
          setActive(0);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setTimeout(() => setOpen(false), 150)}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(list.length - 1, a + 1)); }
          if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(0, a - 1)); }
          if (e.key === "Enter" && list[active]) { e.preventDefault(); pick(list[active]); }
          if (e.key === "Escape") setOpen(false);
        }}
      />
      {open && q.length >= 2 && (
        <ul id={`${id}-list`} role="listbox" className="panel" style={{ position: "absolute", zIndex: 20, left: 0, right: 0, top: "100%", marginTop: 4, padding: 4, listStyle: "none", maxHeight: 340, overflowY: "auto", boxShadow: "0 8px 24px rgba(15,23,41,.14)" }}>
          {res.isLoading && <li className="small muted" style={{ padding: 10 }}>Searching</li>}
          {!res.isLoading && list.length === 0 && <li className="small muted" style={{ padding: 10 }}>No instrument matches “{q}”.</li>}
          {list.map((i, n) => (
            <li
              key={i.id}
              id={`${id}-o${n}`}
              role="option"
              aria-selected={n === active}
              onMouseDown={(e) => { e.preventDefault(); pick(i); }}
              onMouseEnter={() => setActive(n)}
              style={{ padding: "8px 10px", borderRadius: 6, cursor: "pointer", background: n === active ? "#eef5fd" : undefined, display: "flex", justifyContent: "space-between", gap: 12 }}
            >
              <span style={{ minWidth: 0 }}>
                <span style={{ fontWeight: 500 }}>{i.name}</span>
                <span className="small muted"> · {i.symbol}</span>
                <div className="small muted">
                  {CLASS_LABEL[i.asset_class] ?? i.asset_class}
                  {i.sector ? ` · ${i.sector}` : ""}
                  {i.market_cap ? ` · ${i.market_cap} cap` : ""}
                  {i.rating ? ` · ${i.rating}` : ""}
                  {i.maturity ? ` · matures ${date(i.maturity)}` : ""}
                  {i.expiry ? ` · expires ${date(i.expiry)}` : ""}
                </div>
              </span>
              <span className="n small" style={{ whiteSpace: "nowrap" }}>{i.last_price != null ? `₹${plain(i.last_price, 2)}` : ""}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function CheckRow({ c }: { c: CheckLine }) {
  const fmt = (v: string) => pct(v, 2);
  const tag = c.blocks ? <span className="tag tag-bad">Blocks the order</span> : c.needs_override ? <span className="tag tag-warn">Needs a reason</span> : null;
  return (
    <div className="row" style={{ gridTemplateColumns: "22px minmax(0,1fr) auto" }}>
      <StatusDot status={c.after.status} />
      <div style={{ minWidth: 0 }}>
        <div style={{ fontWeight: 500 }}>{c.name} {tag}</div>
        <div className="small muted">
          {c.source.toLowerCase() === "house" ? "House" : "SEBI"} limit, {c.direction === "max" ? "at most" : "at least"} {fmt(c.limit)}{c.severity === "soft" ? ", can be overridden with a reason" : ""}
          {c.after.subject ? ` · ${c.after.subject}` : ""}
        </div>
      </div>
      <div className="n" style={{ textAlign: "right", whiteSpace: "nowrap" }}>
        <span className="muted">{fmt(c.before.value)} → </span>
        <b className={c.after.status === "breach" ? "neg" : ""}>{fmt(c.after.value)}</b>
      </div>
    </div>
  );
}

function PreviewPanel({ p, loading, error, hasInput }: { p: PreviewOut | null; loading: boolean; error: unknown; hasInput: boolean }) {
  const err = problemsOf(error);
  const check = p?.check ?? err?.check ?? null;
  const costs = check ? Object.entries(check.estimated_costs).filter(([k, v]) => k !== "total" && num(v) !== 0) : [];
  const shown = check ? [...check.checks].sort((a, b) => Number(b.blocks) - Number(a.blocks) || Number(b.needs_override) - Number(a.needs_override) || (b.after.status === "ok" ? 0 : 1) - (a.after.status === "ok" ? 0 : 1)) : [];
  const flagged = shown.filter((c) => c.blocks || c.needs_override || c.after.status !== "ok");
  const [all, setAll] = useState(false);
  return (
    <Panel title="Pre-trade check" sub={p ? `Fills at the close of ${date(p.trade_date)}, at most 20% of the day's volume` : "Runs as you type, against every SEBI and house limit"} right={loading ? <span className="small muted">Checking</span> : null}>
      {!hasInput && <div className="empty">Pick an instrument and a size to see costs, market impact and limit checks.</div>}
      {hasInput && err && !check && (
        <div className="note note-bad" role="alert" style={{ marginTop: 12 }}>
          {err.problems.length ? <ul style={{ margin: 0, paddingLeft: 18 }}>{err.problems.map((x) => <li key={x}>{x}</li>)}</ul> : err.message}
        </div>
      )}
      {hasInput && !err && error ? <ErrorBox error={error} /> : null}
      {check && (
        <div aria-live="polite">
          {check.problems.length > 0 && (
            <div className="note note-bad" role="alert" style={{ marginTop: 12 }}>
              <ul style={{ margin: 0, paddingLeft: 18 }}>{check.problems.map((x) => <li key={x}>{x}</li>)}</ul>
            </div>
          )}
          <div style={{ display: "grid", gridTemplateColumns: "repeat(2,minmax(0,1fr))", gap: 14, marginTop: 14 }}>
            <div><div className="kpi-label">Estimated value</div><div className="kpi-value n" style={{ fontSize: 20 }}>{rupees(check.estimated_value)}</div><div className="small muted n">{plain(check.estimated_quantity, 0)} at ₹{plain(check.estimated_price, 2)}</div></div>
            <div><div className="kpi-label">Costs and impact</div><div className="kpi-value n" style={{ fontSize: 20 }}>{rupees(check.estimated_costs.total)}</div><div className="small muted n">plus about {plain(check.estimated_impact_bps, 1)} bps market impact</div></div>
          </div>
          {num(check.days_of_volume) > 1 && (
            <div className="note note-warn" style={{ marginTop: 12 }}>
              This is {plain(check.days_of_volume, 1)} days of the 20% volume cap. It will fill over several sessions while the order stays valid.
            </div>
          )}
          {costs.length > 0 && (
            <details style={{ marginTop: 10 }}>
              <summary className="small" style={{ cursor: "pointer" }}>Cost breakdown</summary>
              <table className="t" style={{ marginTop: 6 }}>
                <tbody>{costs.map(([k, v]) => <tr key={k}><th scope="row">{COST_LABEL[k] ?? k}</th><td className="n">{rupees(v)}</td></tr>)}</tbody>
              </table>
            </details>
          )}
          <h3 style={{ fontSize: 13, margin: "16px 0 4px" }}>What changes</h3>
          {check.impact.map((i) => (
            <div key={i.label} className="row" style={{ gridTemplateColumns: "minmax(0,1fr) auto" }}>
              <span>{i.label}</span>
              <span className="n"><span className="muted">{pct(i.before, 2)} → </span><b>{pct(i.after, 2)}</b></span>
            </div>
          ))}
          <h3 style={{ fontSize: 13, margin: "16px 0 4px", display: "flex", justifyContent: "space-between" }}>
            <span>Limits{flagged.length ? `, ${flagged.length} to look at` : ", all clear"}</span>
            {shown.length > flagged.length && <button type="button" className="linkbtn" onClick={() => setAll((a) => !a)}>{all ? "Show fewer" : `Show all ${shown.length}`}</button>}
          </h3>
          {(all ? shown : flagged).map((c) => <CheckRow key={`${c.id}-${c.after.subject}`} c={c} />)}
          {!all && flagged.length === 0 && <div className="small muted">No limit moves close to its threshold with this order.</div>}
        </div>
      )}
    </Panel>
  );
}

function OpenOrders({ pid }: { pid: string }) {
  const q = useOrders(pid);
  const qc = useQueryClient();
  const cancel = useMutation({
    mutationFn: (oid: string) => post(`/portfolios/${pid}/orders/${oid}/cancel`, {}),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["p", pid] }),
  });
  const rows: OrderRow[] = (q.data ?? []).slice(0, 12);
  return (
    <Panel flush title="Recent orders" sub="Orders fill at the next close. Open orders can be cancelled before the cycle runs.">
      {q.error && <div style={{ padding: 16 }}><ErrorBox error={q.error} /></div>}
      {cancel.error && <div style={{ padding: "0 16px" }}><ErrorBox error={cancel.error} /></div>}
      {rows.length === 0 && !q.isLoading ? (
        <div className="empty">No orders yet.</div>
      ) : (
        <div className="scroll-x">
          <table className="t">
            <thead><tr><th scope="col">Order</th><th scope="col">Size</th><th scope="col">Date</th><th scope="col" style={{ textAlign: "left" }}>Status</th></tr></thead>
            <tbody>
              {rows.map((o) => {
                const live = o.status === "open" || o.status === "partially_filled";
                return (
                  <tr key={o.id}>
                    <th scope="row" style={{ maxWidth: 230, overflow: "hidden", textOverflow: "ellipsis" }} title={o.instrument}>
                      <span className={o.side === "buy" ? "pos" : "neg"} style={{ fontWeight: 600 }}>{o.side === "buy" ? "Buy" : "Sell"}</span> {o.instrument}
                    </th>
                    <td className="n">{o.amount ? rupees(o.amount) : `${plain(o.quantity, 0)} units`}</td>
                    <td className="n">{date(o.trade_date, false)}</td>
                    <td className="l" title={o.reason || undefined}>
                      {live ? (
                        <span style={{ display: "inline-flex", gap: 6, alignItems: "center" }}>
                          <span className="tag tag-neutral">{o.status === "open" ? "Open" : `Part filled, day ${o.sessions_tried} of ${o.valid_sessions}`}</span>
                          <button type="button" className="linkbtn" disabled={cancel.isPending} onClick={() => cancel.mutate(o.id)}>Cancel</button>
                        </span>
                      ) : (
                        <span className={`tag ${o.status === "filled" ? "tag-good" : o.status === "rejected" ? "tag-bad" : "tag-neutral"}`}>{o.status.charAt(0).toUpperCase() + o.status.slice(1).replace("_", " ")}</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

export function OrderTab({ pid, o }: { pid: string; o: Overview }) {
  const qc = useQueryClient();
  const holdings = useHoldings(pid);
  const [inst, setInst] = useState<Instrument | null>(null);
  const [side, setSide] = useState<"buy" | "sell">("buy");
  const [mode, setMode] = useState<"amount" | "quantity">("amount");
  const [size, setSize] = useState("");
  const [purpose, setPurpose] = useState("");
  const [valid, setValid] = useState(5);
  const [thesis, setThesis] = useState("");
  const [conviction, setConviction] = useState(3);
  const [horizon, setHorizon] = useState("1_to_3y");
  const [exit, setExit] = useState("");
  const [override, setOverride] = useState("");
  const [done, setDone] = useState<PlaceOut | null>(null);

  const isDeriv = !!inst && DERIVATIVES.has(inst.asset_class);
  const sizeNum = num(size.replace(/,/g, ""));
  const sizeOk = Number.isFinite(sizeNum) && sizeNum > 0;
  const amountRupees = mode === "amount" ? sizeNum * 1e7 : NaN; // amounts are typed in ₹ crore
  const req = useMemo(() => {
    if (!inst || !sizeOk || (isDeriv && !purpose)) return null;
    return {
      instrument_id: inst.id,
      side,
      ...(mode === "amount" ? { amount: amountRupees.toFixed(2) } : { quantity: sizeNum.toFixed(isDeriv || inst.lot_size > 1 ? 0 : 3) }),
      purpose: isDeriv ? purpose : null,
      valid_sessions: valid,
    };
  }, [inst, sizeOk, isDeriv, purpose, side, mode, amountRupees, sizeNum, valid]);
  const debounced = useDebounced(req, 350);
  const preview = useQuery({
    queryKey: ["p", pid, "preview", debounced],
    queryFn: () => post<PreviewOut>(`/portfolios/${pid}/orders/preview`, debounced),
    enabled: !!debounced,
    retry: false,
    staleTime: 15_000,
  });
  const fresh = debounced === req;
  const check = preview.data?.check ?? problemsOf(preview.error)?.check ?? null;
  const needsOverride = !!check?.checks.some((c) => c.needs_override);
  const blocked = !!check && (check.blocked || check.problems.length > 0);

  const place = useMutation({
    mutationFn: () => post<PlaceOut>(`/portfolios/${pid}/orders`, { ...req, journal: { thesis: thesis.trim(), conviction, horizon, exit_trigger: exit.trim(), override_reason: needsOverride ? override.trim() : null } }),
    onSuccess: (r) => {
      setDone(r);
      setSize("");
      setThesis("");
      setExit("");
      setOverride("");
      setInst(null);
      void qc.invalidateQueries({ queryKey: ["p", pid] });
    },
  });

  const held = inst ? holdings.data?.rows.find((r) => r.id === inst.id) : undefined;
  const journalOk = thesis.trim().length >= MIN_THESIS && exit.trim().length >= MIN_EXIT && (!needsOverride || override.trim().length >= MIN_THESIS);
  const canPlace = !!req && fresh && !!preview.data && !blocked && journalOk && !place.isPending;
  const why = !req ? "Choose an instrument and a size." : !fresh || preview.isFetching ? "Waiting for the pre-trade check." : blocked || preview.error ? "The pre-trade check stops this order." : !journalOk ? "Complete the decision journal." : "";

  return (
    <div className="grid">
      {done && (
        <div className="s12 note note-good" role="status" style={{ display: "flex", justifyContent: "space-between", gap: 12, alignItems: "center" }}>
          <span>Order placed for the close of {date(done.trade_date)}. Its journal entry is sealed as <span style={{ fontFamily: "ui-monospace,monospace" }}>{done.journal_hash.slice(0, 12)}…</span></span>
          <button type="button" className="linkbtn" onClick={() => setDone(null)}>Dismiss</button>
        </div>
      )}
      <form
        className="s7"
        style={{ display: "grid", gap: 16, alignContent: "start" }}
        onSubmit={(e) => {
          e.preventDefault();
          if (canPlace) place.mutate();
        }}
      >
        <Panel title="Order" sub={`Paper order against ${o.portfolio.scheme.name} rules. Net assets ${rupees(o.net_assets)}.`}>
          <div style={{ display: "grid", gap: 14, marginTop: 14 }}>
            <div>
              <div className="label">Instrument</div>
              <InstrumentPicker value={inst} onChange={(i) => { setInst(i); setPurpose(""); setDone(null); }} />
              {held && <div className="hint n">You hold {plain(held.quantity, 0)} units, {pct(held.weight, 2)} of net assets{held.fund_weight != null ? `; the real fund holds ${pct(held.fund_weight, 2)}` : ""}.</div>}
              {inst && !held && <div className="hint">You do not hold this yet.</div>}
            </div>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 16, alignItems: "flex-end" }}>
              <div><div className="label" style={{ marginBottom: 6 }}>Side</div><Seg label="Side" value={side} onChange={setSide} options={[{ value: "buy", label: "Buy" }, { value: "sell", label: "Sell" }]} /></div>
              <div><div className="label" style={{ marginBottom: 6 }}>Size by</div><Seg label="Size by" value={mode} onChange={(m) => { setMode(m); setSize(""); }} options={[{ value: "amount", label: "Amount" }, { value: "quantity", label: isDeriv ? "Contracts (units)" : "Quantity" }]} /></div>
              <label className="label" style={{ flex: "1 1 160px" }}>
                {mode === "amount" ? "Amount, ₹ crore" : `Quantity${inst && inst.lot_size > 1 ? `, lot of ${inst.lot_size}` : ""}`}
                <input className="field n" inputMode="decimal" value={size} onChange={(e) => setSize(e.target.value)} placeholder={mode === "amount" ? "e.g. 25" : "e.g. 1000"} aria-describedby="size-hint" />
              </label>
              <label className="label" style={{ width: 150 }}>
                Valid for
                <select className="field" value={valid} onChange={(e) => setValid(Number(e.target.value))}>
                  {[1, 3, 5, 10, 20].map((n) => <option key={n} value={n}>{n} session{n > 1 ? "s" : ""}</option>)}
                </select>
              </label>
            </div>
            <div id="size-hint" className="hint n">
              {mode === "amount" && sizeOk ? `${rupees(amountRupees)}, ${pct(amountRupees / num(o.net_assets), 2)} of net assets.` : "Unfilled size carries to the next session until the order expires."}
            </div>
            {isDeriv && (
              <fieldset style={{ border: 0, padding: 0, margin: 0 }}>
                <legend className="label">Purpose of this derivative</legend>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(3,minmax(0,1fr))", gap: 8, marginTop: 6 }}>
                  {PURPOSE.map((p) => (
                    <label key={p.value} className="person" style={{ alignItems: "flex-start", minHeight: 0, borderColor: purpose === p.value ? "var(--focus)" : undefined, background: purpose === p.value ? "#f2f7fd" : undefined }}>
                      <input type="radio" name="purpose" value={p.value} checked={purpose === p.value} onChange={() => setPurpose(p.value)} style={{ marginTop: 3 }} />
                      <span><b>{p.label}</b><div className="small muted">{p.hint}</div></span>
                    </label>
                  ))}
                </div>
              </fieldset>
            )}
          </div>
        </Panel>

        <Panel title="Decision journal" sub="Required for every order and sealed when you place it. Leadership reads this alongside the outcome.">
          <div style={{ display: "grid", gap: 14, marginTop: 14 }}>
            <label className="label">
              Why this, and why now?<span className="count n">{thesis.trim().length} / {MIN_THESIS} minimum</span>
              <textarea className="field" rows={4} maxLength={4000} value={thesis} onChange={(e) => setThesis(e.target.value)} placeholder="The thesis, what the market is missing, and why the timing is right." />
            </label>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 16 }}>
              <div>
                <div className="label" style={{ marginBottom: 6 }}>Conviction</div>
                <Seg label="Conviction" value={String(conviction)} onChange={(v) => setConviction(Number(v))} options={["1", "2", "3", "4", "5"].map((v) => ({ value: v, label: v }))} />
              </div>
              <label className="label" style={{ flex: "1 1 200px" }}>
                Expected holding period
                <select className="field" value={horizon} onChange={(e) => setHorizon(e.target.value)}>
                  {Object.entries(HORIZON_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                </select>
              </label>
            </div>
            <label className="label">
              What would prove you wrong?<span className="count n">{exit.trim().length} / {MIN_EXIT} minimum</span>
              <input className="field" maxLength={2000} value={exit} onChange={(e) => setExit(e.target.value)} placeholder="The signal that would make you exit." />
            </label>
            {needsOverride && (
              <label className="label">
                <span className="tag tag-warn" style={{ marginRight: 6 }}>House limit</span>Reason for overriding the house limit<span className="count n">{override.trim().length} / {MIN_THESIS} minimum</span>
                <textarea className="field" rows={3} maxLength={2000} value={override} onChange={(e) => setOverride(e.target.value)} placeholder="Why the breach is justified and how long it will last." />
                <div className="hint">Soft limits can be exceeded with a reason. Compliance sees every override.</div>
              </label>
            )}
          </div>
        </Panel>

        <div style={{ display: "flex", gap: 12, alignItems: "center", justifyContent: "flex-end" }}>
          {!canPlace && why && <span className="small muted">{why}</span>}
          <button type="submit" className="btn btn-primary" disabled={!canPlace} style={{ minWidth: 180 }}>
            {place.isPending ? "Placing" : `Place ${side} order`}
          </button>
        </div>
        {place.error && (
          <div className="note note-bad" role="alert">
            {problemsOf(place.error)?.problems.length ? <ul style={{ margin: 0, paddingLeft: 18 }}>{problemsOf(place.error)!.problems.map((x) => <li key={x}>{x}</li>)}</ul> : (place.error as Error).message}
          </div>
        )}
      </form>
      <div className="s5" style={{ display: "grid", gap: 16, alignContent: "start" }}>
        <PreviewPanel p={preview.data ?? null} loading={!!req && (!fresh || preview.isFetching)} error={preview.error} hasInput={!!req} />
        <OpenOrders pid={pid} />
      </div>
    </div>
  );
}
