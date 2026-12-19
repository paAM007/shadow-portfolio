// Formatting for an Indian fund audience: ₹ crore, en-IN grouping, signed percentages with a true minus.

const MINUS = "−";
const CRORE = 1e7;
const inr = (d: number) => new Intl.NumberFormat("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d });
const fmtCache = new Map<number, Intl.NumberFormat>();
const nf = (d: number) => {
  let f = fmtCache.get(d);
  if (!f) fmtCache.set(d, (f = inr(d)));
  return f;
};

export const num = (v: number | string | null | undefined): number => (v == null || v === "" ? NaN : Number(v));

function signed(v: number, body: string, always: boolean): string {
  if (v < 0) return MINUS + body;
  if (always && v > 0) return "+" + body;
  return body;
}

/** 0.0123 -> "+1.23%" (signed) or "1.23%". */
export function pct(v: number | string | null | undefined, digits = 1, sign = false): string {
  const x = num(v);
  if (!Number.isFinite(x)) return "—";
  return signed(x, nf(digits).format(Math.abs(x * 100)) + "%", sign);
}

/** Percentage points: 0.0123 -> "+1.2 pp". */
export function pp(v: number | null | undefined, digits = 1): string {
  const x = num(v);
  if (!Number.isFinite(x)) return "—";
  return signed(x, nf(digits).format(Math.abs(x * 100)) + " pp", true);
}

/** Rupees -> "₹2,351.4 Cr". */
export function crore(v: number | string | null | undefined, digits = 1, sign = false): string {
  const x = num(v);
  if (!Number.isFinite(x)) return "—";
  return signed(x, "₹" + nf(digits).format(Math.abs(x / CRORE)) + " Cr", sign);
}

/** Rupees -> "2,351.4" (crore, no unit) for tables headed "₹ Cr". */
export function cr(v: number | string | null | undefined, digits = 1): string {
  const x = num(v);
  if (!Number.isFinite(x)) return "—";
  return signed(x, nf(digits).format(Math.abs(x / CRORE)), false);
}

/** Rupees, adaptive: ₹12.4 lakh / ₹3.2 Cr / ₹4,512. */
export function rupees(v: number | string | null | undefined): string {
  const x = num(v);
  if (!Number.isFinite(x)) return "—";
  const a = Math.abs(x);
  const body = a >= CRORE ? nf(2).format(a / CRORE) + " Cr" : a >= 1e5 ? nf(2).format(a / 1e5) + " lakh" : nf(0).format(a);
  return signed(x, "₹" + body, false);
}

export function money(v: number | string | null | undefined, digits = 2): string {
  const x = num(v);
  if (!Number.isFinite(x)) return "—";
  return signed(x, "₹" + nf(digits).format(Math.abs(x)), false);
}

export function plain(v: number | string | null | undefined, digits = 2, sign = false): string {
  const x = num(v);
  if (!Number.isFinite(x)) return "—";
  return signed(x, nf(digits).format(Math.abs(x)), sign);
}

/** A ratio such as Sharpe or an information ratio: "1.36", "−0.48" (a true minus, like every other figure). */
export function ratio(v: number | string | null | undefined, digits = 2): string {
  const x = num(v);
  if (!Number.isFinite(x)) return "—";
  return signed(x, nf(digits).format(Math.abs(x)), false);
}

export const tone = (v: number | null | undefined) =>
  v == null || !Number.isFinite(v) || Math.abs(v) < 1e-12 ? "" : v > 0 ? "pos" : "neg";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export function date(iso: string | null | undefined, withYear = true): string {
  if (!iso) return "—";
  // A timestamp is dated in IST, not UTC: 2 am IST on the 20th is still the 19th in UTC.
  const day = iso.length > 10 && iso.includes("T") ? new Date(iso).toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" }) : iso.slice(0, 10);
  const [y, m, d] = day.split("-").map(Number);
  if (!y || !m || !d) return iso;
  return `${d} ${MONTHS[m - 1]}${withYear ? " " + y : ""}`;
}

export function dateTime(iso: string): string {
  const t = new Date(iso);
  return t.toLocaleString("en-IN", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata" }) + " IST";
}

export const BUCKET_LABEL: Record<string, string> = {
  domestic_equity: "Domestic equity",
  overseas_equity: "Overseas equity",
  debt: "Debt",
  money_market: "Money market",
  reits_invits: "REITs and InvITs",
  derivatives: "Derivatives",
  cash: "Cash",
};

export const CLASS_LABEL: Record<string, string> = {
  equity: "Equity",
  overseas_equity: "Overseas equity",
  reit: "REIT",
  invit: "InvIT",
  gsec: "G-sec",
  sdl: "SDL",
  corporate_bond: "Corporate bond",
  tbill: "T-bill",
  cp: "Commercial paper",
  cd: "Certificate of deposit",
  treps: "TREPS",
  index_future: "Index future",
  stock_future: "Stock future",
  index_option: "Index option",
  stock_option: "Stock option",
};

export const HORIZON_LABEL: Record<string, string> = {
  under_3m: "Under 3 months",
  "3_to_12m": "3 to 12 months",
  "1_to_3y": "1 to 3 years",
  over_3y: "Over 3 years",
};

export const initials = (name: string) =>
  name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0]?.toUpperCase())
    .join("");
