import type { ReactNode } from "react";
import { ApiError } from "../api/client";

export function Panel({ title, sub, right, className = "", flush, children, id }: {
  title?: ReactNode; sub?: ReactNode; right?: ReactNode; className?: string; flush?: boolean; children?: ReactNode; id?: string;
}) {
  return (
    <section className={`panel ${flush ? "flush" : ""} ${className}`} aria-labelledby={id && title ? `${id}-h` : undefined}>
      {(title || right) && (
        <div className="panel-head">
          <div>
            {title && <h2 id={id ? `${id}-h` : undefined}>{title}</h2>}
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

export function Kpi({ label, value, sub, subClass = "" }: { label: string; value: ReactNode; sub?: ReactNode; subClass?: string }) {
  return (
    <div>
      <div className="kpi-label">{label}</div>
      <div className="kpi-value n">{value}</div>
      {sub != null && <div className={`kpi-sub n ${subClass}`}>{sub}</div>}
    </div>
  );
}

export function Skeleton({ height = 200 }: { height?: number }) {
  return <div className="skeleton" style={{ height }} aria-hidden="true" />;
}

export function Loading({ rows = 2 }: { rows?: number }) {
  return (
    <div className="grid" aria-busy="true" aria-label="Loading">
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
      <span style={{ position: "absolute", left: "50%", top: 0, bottom: 0, width: 1, background: "#C3CAD6" }} />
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
