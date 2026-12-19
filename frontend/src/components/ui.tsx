import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { ApiError } from "../api/client";

/** A small "i" that shows an explanation on hover or keyboard focus, so screens stay short. */
export function Info({ text }: { text: string }) {
  return (
    <span className="info" tabIndex={0} role="img" aria-label={text} data-tip={text}>
      <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="7" fill="none" stroke="currentColor" strokeWidth="1.4" /><path d="M8 7v4.5M8 4.6v.1" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" /></svg>
    </span>
  );
}

export function Panel({ title, sub, info, right, className = "", flush, children, id }: {
  title?: ReactNode; sub?: ReactNode; info?: string; right?: ReactNode; className?: string; flush?: boolean; children?: ReactNode; id?: string;
}) {
  return (
    <section className={`panel ${flush ? "flush" : ""} ${className}`} aria-labelledby={id && title ? `${id}-h` : undefined}>
      {(title || right) && (
        <div className="panel-head">
          <div style={{ minWidth: 0 }}>
            {title && <h2 id={id ? `${id}-h` : undefined}>{title}{info && <Info text={info} />}</h2>}
            {sub && <div className="sub">{sub}</div>}
          </div>
          {right}
        </div>
      )}
      {children}
    </section>
  );
}

export function Seg<T extends string>({ options, value, onChange, label, className = "" }: {
  options: { value: T; label: ReactNode }[]; value: T; onChange: (v: T) => void; label: string; className?: string;
}) {
  return (
    <div className={`seg ${className}`} role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o.value} type="button" aria-pressed={o.value === value} onClick={() => onChange(o.value)}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function Kpi({ label, value, sub, subClass = "", info, accent }: {
  label: string; value: ReactNode; sub?: ReactNode; subClass?: string; info?: string; accent?: "good" | "bad" | "warn" | "brand";
}) {
  return (
    <div className={`kpi${accent ? ` kpi-${accent}` : ""}`}>
      <div className="kpi-label">{label}{info && <Info text={info} />}</div>
      <div className="kpi-value n">{value}</div>
      {sub != null && <div className={`kpi-sub ${subClass}`}>{sub}</div>}
    </div>
  );
}

/** Short facts under a page title, as chips instead of a sentence. */
export function Meta({ items }: { items: (ReactNode | null | false | undefined)[] }) {
  return (
    <div className="meta">
      {items.filter(Boolean).map((x, i) => <span key={i}>{x}</span>)}
    </div>
  );
}

export function Skeleton({ height = 200 }: { height?: number }) {
  return <div className="skeleton" style={{ height }} aria-hidden="true" />;
}

export function Loading({ rows = 2 }: { rows?: number }) {
  return (
    <div className="grid" role="status" aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className={i % 2 ? "s5" : "s7"}>
          <Skeleton height={280} />
        </div>
      ))}
    </div>
  );
}

export function ErrorBox({ error }: { error: unknown }) {
  const msg = error instanceof ApiError || error instanceof Error ? error.message : "Something went wrong.";
  return (
    <div className="note note-bad" role="alert">
      {msg}
      {error instanceof ApiError && (error.status === 404 || error.status === 403) && <> <Link to="/">Go to your home page</Link></>}
    </div>
  );
}

export function StatusDot({ status }: { status: "ok" | "warn" | "breach" | string }) {
  const cls = status === "breach" ? "dot-breach" : status === "warn" ? "dot-warn" : "dot-ok";
  const sym = status === "breach" ? "!" : status === "warn" ? "!" : "✓";
  const text = status === "breach" ? "Breached" : status === "warn" ? "Close to the limit" : "Within the limit";
  return (
    <span className={`dot ${cls}`} title={text}>
      <span aria-hidden="true">{sym}</span>
      <span className="sr-only">{text}</span>
    </span>
  );
}

/** A horizontal bar centred on zero (for active weights and attribution effects). */
export function DivergingBar({ value, max, color }: { value: number; max: number; color?: string }) {
  const w = max > 0 ? Math.min(1, Math.abs(value) / max) * 50 : 0;
  const c = color ?? (value >= 0 ? "var(--good)" : "var(--bad)");
  return (
    <span style={{ position: "relative", display: "block", height: 14 }} aria-hidden="true">
      <span style={{ position: "absolute", left: "50%", top: 0, bottom: 0, width: 1, background: "var(--line-strong)" }} />
      <span
        style={{
          position: "absolute",
          top: 2,
          bottom: 2,
          borderRadius: 3,
          background: c,
          left: value >= 0 ? "50%" : `${50 - w}%`,
          width: `${w}%`,
        }}
      />
    </span>
  );
}

/** Beside a required text box: how many more characters it needs, or that it is long enough. */
export function MinLength({ text, min }: { text: string; min: number }) {
  const left = min - text.trim().length;
  return left > 0 ? (
    <span className="count n">{left} more character{left === 1 ? "" : "s"}</span>
  ) : (
    <span className="count ok">Long enough</span>
  );
}
