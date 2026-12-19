import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, api, post } from "../../api/client";
import { useHoldings, useOrders } from "../../api/hooks";
import type { CheckLine, Instrument, OrderCheck, OrderRow, Overview } from "../../api/types";
import { ErrorBox, Panel, Seg, StatusDot, MinLength } from "../../components/ui";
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
  { value: "hedge", label: "Hedge", hint: "Cuts market exposure" },
  { value: "covered_call", label: "Covered call", hint: "Calls on shares held, up to 15% of equity" },
  { value: "exposure", label: "Exposure", hint: "Adds exposure, counts to 100% gross" },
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
  const refocus = useRef(false);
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
          <span className="small muted">, {value.symbol}, {CLASS_LABEL[value.asset_class] ?? value.asset_class}{value.last_price != null ? `, last ₹${plain(value.last_price, 2)}` : ""}</span>
        </span>
        <button type="button" className="linkbtn" onClick={() => { refocus.current = true; onChange(null); }}>Change</button>
      </div>
    );
  }
  return (
    <div style={{ position: "relative" }}>
      <input
        id={`${id}-q`}
        ref={(el) => { if (el && refocus.current) { refocus.current = false; el.focus(); } }}
        className="field"
        role="combobox"
        aria-expanded={open && list.length > 0}
        aria-controls={`${id}-list`}
        aria-autocomplete="list"
        aria-activedescendant={open && list[active] ? `${id}-o${active}` : undefined}
        autoComplete="off"
        placeholder="Search name, symbol or ISIN"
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
        <ul id={`${id}-list`} role="listbox" className="panel" style={{ position: "absolute", zIndex: 20, left: 0, right: 0, top: "100%", marginTop: 4, padding: 4, listStyle: "none", maxHeight: 340, overflowY: "auto", boxShadow: "var(--shadow)" }}>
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
              style={{ padding: "8px 10px", borderRadius: 6, cursor: "pointer", background: n === active ? "var(--sel)" : undefined, display: "flex", justifyContent: "space-between", gap: 12 }}
            >
              <span style={{ minWidth: 0 }}>
                <span style={{ fontWeight: 500 }}>{i.name}</span>
                <span className="small muted">, {i.symbol}</span>
                <div className="small muted">
                  {CLASS_LABEL[i.asset_class] ?? i.asset_class}
                  {i.sector ? `, ${i.sector}` : ""}
                  {i.market_cap ? `, ${i.market_cap} cap` : ""}
                  {i.rating ? `, ${i.rating}` : ""}
                  {i.maturity ? `, matures ${date(i.maturity)}` : ""}
                  {i.expiry ? `, expires ${date(i.expiry)}` : ""}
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
  const tag = c.blocks ? <span className="tag tag-bad">Blocks</span> : c.needs_override ? <span className="tag tag-warn">Needs reason</span> : c.after.status === "breach" ? <span className="tag tag-neutral" title="This limit is already breached. The order does not add to it, so it needs no reason.">Not made worse</span> : null;
  return (
    <div className="row" style={{ gridTemplateColumns: "22px minmax(0,1fr) auto" }}>
      <StatusDot status={c.after.status} />
      <div style={{ minWidth: 0 }}>
        <div style={{ fontWeight: 500 }}>{c.name} {tag}</div>
        <div className="small muted">
          {c.source.toLowerCase() === "house" ? "House" : "SEBI"}, {c.direction === "max" ? "max" : "min"} {fmt(c.limit)}{c.severity === "soft" ? ", soft" : ""}
          {c.after.subject ? `, ${c.after.subject}` : ""}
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
    <Panel title="Pre-trade check" sub={p ? `Fills at close ${date(p.trade_date)}` : "Live, against every SEBI and house limit"} info="Orders fill at the next close, up to 20% of that day's volume." right={loading ? <span className="small muted">Checking…</span> : null}>
      {!hasInput && <div className="empty">Pick an instrument and size.</div>}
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
            <div><div className="kpi-label">Value</div><div className="kpi-value n" style={{ fontSize: 20 }}>{rupees(check.estimated_value)}</div><div className="small muted n">{plain(check.estimated_quantity, 0)} at ₹{plain(check.estimated_price, 2)}</div></div>
            <div><div className="kpi-label">Costs</div><div className="kpi-value n" style={{ fontSize: 20 }}>{rupees(check.estimated_costs.total)}</div><div className="small muted n">+ ~{plain(check.estimated_impact_bps, 1)} bps impact</div></div>
          </div>
          {num(check.days_of_volume) > 1 && (
            <div className="note note-warn" style={{ marginTop: 12 }}>
              {plain(check.days_of_volume, 1)}× the daily volume cap: fills over several sessions.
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
          <h3 style={{ margin: "18px 0 4px" }}>Impact</h3>
          {check.impact.map((i) => (
            <div key={i.label} className="row" style={{ gridTemplateColumns: "minmax(0,1fr) auto" }}>
              <span>{i.label}</span>
              <span className="n"><span className="muted">{pct(i.before, 2)} → </span><b>{pct(i.after, 2)}</b></span>
            </div>
          ))}
          <h3 style={{ margin: "18px 0 4px", display: "flex", justifyContent: "space-between" }}>
            <span>Limits{flagged.length ? `, ${flagged.length} flagged` : ", all clear"}</span>
            {shown.length > flagged.length && <button type="button" className="linkbtn" onClick={() => setAll((a) => !a)}>{all ? "Fewer" : `All ${shown.length}`}</button>}
          </h3>
          {(all ? shown : flagged).map((c) => <CheckRow key={`${c.id}-${c.after.subject}`} c={c} />)}
          {!all && flagged.length === 0 && <div className="small muted">No limit near its threshold.</div>}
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
    <Panel flush title="Recent orders" info="Orders fill at the next close. Open orders can be cancelled before the daily run.">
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
                    <th scope="row" style={{ whiteSpace: "normal", minWidth: 140 }} title={o.instrument}>
                      <span className={o.side === "buy" ? "pos" : "neg"} style={{ fontWeight: 600 }}>{o.side === "buy" ? "Buy" : "Sell"}</span> {o.instrument}
                    </th>
                    <td className="n">{o.amount ? rupees(o.amount) : `${plain(o.quantity, 0)} units`}</td>
                    <td className="n">{date(o.trade_date, false)}</td>
                    <td className="l" title={o.reason || undefined}>
                      {live ? (
                        <span style={{ display: "inline-flex", gap: 6, alignItems: "center" }}>
                          <span className="tag tag-neutral" title={`Tried on ${o.sessions_tried} of ${o.valid_sessions} sessions`}>{o.status === "open" ? "Open" : `${filledPct(o)} filled, day ${o.sessions_tried} of ${o.valid_sessions}`}</span>
                          <button type="button" className="linkbtn" disabled={cancel.isPending} aria-label={`Cancel the ${o.side} order for ${o.instrument}`}
                            onClick={() => { if (window.confirm(`Cancel the ${o.side} order for ${o.instrument}? The part not yet filled will not trade. This is recorded in the audit trail.`)) cancel.mutate(o.id); }}>Cancel</button>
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

function filledPct(o: OrderRow): string {
  const want = o.amount != null ? num(o.amount) : num(o.quantity ?? "0");
  const got = o.amount != null ? num(o.filled_amount) : num(o.filled_quantity);
  return want > 0 ? `${Math.min(99, Math.floor((got / want) * 100))}%` : "Part";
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
  const [done, setDone] = useState<(PlaceOut & { what: string }) | null>(null);
  const doneRef = useRef<HTMLDivElement>(null);
  useEffect(() => { if (done) doneRef.current?.scrollIntoView({ block: "center", behavior: "smooth" }); }, [done]);

  const isDeriv = !!inst && DERIVATIVES.has(inst.asset_class);
  const sizeText = size.replace(/,/g, "").trim();
  const sizeNum = /^\d*\.?\d+$/.test(sizeText) ? Number(sizeText) : NaN;
  const sizeOk = Number.isFinite(sizeNum) && sizeNum > 0;
  const sizeBad = sizeText !== "" && !sizeOk;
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
      setDone({ ...r, what: `${side === "buy" ? "Buy" : "Sell"} ${mode === "amount" ? rupees(amountRupees) : `${plain(sizeNum, 0)} units`} of ${inst?.name ?? ""}` });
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
  const why = sizeBad ? "Fix the size" : !req ? "Pick an instrument and size" : !fresh || preview.isFetching ? "Checking…" : blocked || preview.error ? "Blocked by the pre-trade check" : !journalOk ? "Complete the journal" : "";

  return (
    <div className="grid">
      <form
        className="s7"
        style={{ display: "grid", gap: 16, alignContent: "start" }}
        onSubmit={(e) => {
          e.preventDefault();
          if (canPlace) place.mutate();
        }}
      >
        <Panel title="What to trade" sub={`Your portfolio is ${rupees(o.net_assets)}. ${o.portfolio.scheme.name} limits apply.`}>
          <div style={{ display: "grid", gap: 14, marginTop: 14 }}>
            <div>
              <div className="label">Instrument</div>
              <InstrumentPicker value={inst} onChange={(i) => { setInst(i); setPurpose(""); setDone(null); }} />
              {held && <div className="hint n">You hold {plain(held.quantity, 0)} {inst && DERIVATIVES.has(inst.asset_class) ? "contracts" : inst?.asset_class === "equity" ? "shares" : "units"}, {pct(held.weight, 2)} of your portfolio{held.fund_weight != null ? `, fund ${pct(held.fund_weight, 2)}` : ""}</div>}
              {inst && !held && <div className="hint">You do not hold this.</div>}
            </div>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 16, alignItems: "flex-end" }}>
              <div><div className="label" style={{ marginBottom: 6 }}>Side</div><Seg label="Side" className={side} value={side} onChange={setSide} options={[{ value: "buy", label: "Buy" }, { value: "sell", label: "Sell" }]} /></div>
              <div><div className="label" style={{ marginBottom: 6 }}>Size by</div><Seg label="Size by" value={mode} onChange={(m) => { setMode(m); setSize(""); }} options={[{ value: "amount", label: "Amount" }, { value: "quantity", label: isDeriv ? "Contracts" : "Quantity" }]} /></div>
              <label className="label" style={{ flex: "1 1 160px" }}>
                {mode === "amount" ? "Amount, ₹ Cr" : `Quantity${inst && inst.lot_size > 1 ? ` (lot ${inst.lot_size})` : ""}`}
                <input className="field n" inputMode="decimal" aria-invalid={sizeBad || undefined} value={size} onChange={(e) => setSize(e.target.value)} placeholder={mode === "amount" ? "e.g. 25" : "e.g. 1000"} aria-describedby="size-hint" />
              </label>
              <label className="label" style={{ width: 150 }}>
                Valid for
                <select className="field" value={valid} onChange={(e) => setValid(Number(e.target.value))}>
                  {[1, 3, 5, 10, 20].map((n) => <option key={n} value={n}>{n} session{n > 1 ? "s" : ""}</option>)}
                </select>
              </label>
            </div>
            <div id="size-hint" className="hint n">
              {sizeBad ? <span className="neg">Enter a positive number{mode === "amount" ? " of crore, such as 25 or 2.5" : ", such as 1000"}.</span>
                : mode === "amount" && sizeOk ? `${rupees(amountRupees)}, ${pct(amountRupees / num(o.net_assets), 2)} of your portfolio` : "Unfilled size carries over until the order expires."}
            </div>
            {isDeriv && (
              <fieldset style={{ border: 0, padding: 0, margin: 0 }}>
                <legend className="label">Purpose</legend>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(3,minmax(0,1fr))", gap: 8, marginTop: 6 }}>
                  {PURPOSE.map((p) => (
                    <label key={p.value} className="person" style={{ alignItems: "flex-start", minHeight: 0, borderColor: purpose === p.value ? "var(--focus)" : undefined, background: purpose === p.value ? "var(--sel)" : undefined }}>
                      <input type="radio" name="purpose" value={p.value} checked={purpose === p.value} onChange={() => setPurpose(p.value)} style={{ marginTop: 3 }} />
                      <span><b>{p.label}</b><div className="small muted">{p.hint}</div></span>
                    </label>
                  ))}
                </div>
              </fieldset>
            )}
          </div>
        </Panel>

        <Panel title="Decision journal" info="Required for every order and sealed when you place it. Leadership reads it alongside the outcome.">
          <div style={{ display: "grid", gap: 14, marginTop: 14 }}>
            <label className="label">
              Thesis: why this, why now?<MinLength text={thesis} min={MIN_THESIS} />
              <textarea className="field" rows={4} maxLength={4000} value={thesis} onChange={(e) => setThesis(e.target.value)} placeholder="What the market is missing, and why now." />
            </label>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 16 }}>
              <div>
                <div className="label" style={{ marginBottom: 6 }}>Conviction</div>
                <Seg label="Conviction" value={String(conviction)} onChange={(v) => setConviction(Number(v))} options={["1", "2", "3", "4", "5"].map((v) => ({ value: v, label: v }))} />
              </div>
              <label className="label" style={{ flex: "1 1 200px" }}>
                Horizon
                <select className="field" value={horizon} onChange={(e) => setHorizon(e.target.value)}>
                  {Object.entries(HORIZON_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                </select>
              </label>
            </div>
            <label className="label">
              Exit trigger: what proves you wrong?<MinLength text={exit} min={MIN_EXIT} />
              <input className="field" maxLength={2000} value={exit} onChange={(e) => setExit(e.target.value)} placeholder="The signal that makes you exit." />
            </label>
            {needsOverride && (
              <label className="label">
                <span className="tag tag-warn" style={{ marginRight: 6 }}>Override</span>Why breach the house limit?<MinLength text={override} min={MIN_THESIS} />
                <textarea className="field" rows={3} maxLength={2000} value={override} onChange={(e) => setOverride(e.target.value)} placeholder="Why it is justified, and for how long." />
                <div className="hint">Compliance reviews every override.</div>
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
        {done && (
          <div ref={doneRef} className="note note-good" role="status" style={{ display: "flex", justifyContent: "space-between", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
            <span><b>Order placed.</b> {done.what}, at the close on {date(done.trade_date)}. Journal entry sealed. <Link to={`/p/${pid}/journal`}>Open the journal</Link></span>
            <button type="button" className="linkbtn" onClick={() => setDone(null)}>Dismiss</button>
          </div>
        )}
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
