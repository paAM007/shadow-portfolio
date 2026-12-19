import { type ReactNode, useMemo, useState } from "react";

export interface Col<T> {
  key: string;
  label: ReactNode;
  value?: (r: T) => number | string | null | undefined;
  render: (r: T) => ReactNode;
  align?: "left" | "right";
  width?: string;
  className?: (r: T) => string;
}

export function SortTable<T>({ rows, cols, rowKey, initial, foot, onRowClick, selected, minWidth = 720, caption, rowClass }: {
  rows: T[];
  cols: Col<T>[];
  rowKey: (r: T) => string;
  initial?: { key: string; dir: 1 | -1 };
  foot?: ReactNode;
  onRowClick?: (r: T) => void;
  selected?: string | null;
  minWidth?: number;
  caption?: string;
  rowClass?: (r: T) => string | undefined;
}) {
  const [sort, setSort] = useState(initial ?? null);
  const sorted = useMemo(() => {
    if (!sort) return rows;
    const col = cols.find((c) => c.key === sort.key);
    if (!col?.value) return rows;
    const get = col.value;
    return [...rows].sort((a, b) => {
      const x = get(a), y = get(b);
      if (x == null || (typeof x === "number" && !Number.isFinite(x))) return 1;
      if (y == null || (typeof y === "number" && !Number.isFinite(y))) return -1;
      return (x < y ? -1 : x > y ? 1 : 0) * sort.dir;
    });
  }, [rows, cols, sort]);

  return (
    <div className="scroll-x">
      <table className="t" style={{ minWidth }}>
        {caption && <caption className="sr-only">{caption}</caption>}
        <thead>
          <tr>
            {cols.map((c, i) => {
              const active = sort?.key === c.key;
              const align = c.align ?? (i === 0 ? "left" : "right");
              return (
                <th key={c.key} scope="col" style={{ width: c.width, textAlign: align }} aria-sort={active ? (sort!.dir === 1 ? "ascending" : "descending") : undefined}>
                  {c.value ? (
                    <button type="button" className="sortbtn" onClick={() => setSort({ key: c.key, dir: active && sort!.dir === -1 ? 1 : -1 })}>
                      {c.label}
                      <span aria-hidden="true" style={{ opacity: active ? 1 : 0.25 }}>{active && sort!.dir === 1 ? "↑" : "↓"}</span>
                    </button>
                  ) : (
                    c.label
                  )}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {sorted.map((r) => {
            const k = rowKey(r);
            return (
              <tr key={k} className={selected === k ? "sel" : rowClass?.(r)} onClick={onRowClick ? () => onRowClick(r) : undefined} style={onRowClick ? { cursor: "pointer" } : undefined}>
                {cols.map((c, i) => {
                  const align = c.align ?? (i === 0 ? "left" : "right");
                  const cls = `${align === "left" ? "l" : "n"} ${c.className?.(r) ?? ""}`;
                  return i === 0 ? (
                    <th key={c.key} scope="row" className={cls}>{c.render(r)}</th>
                  ) : (
                    <td key={c.key} className={cls}>{c.render(r)}</td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
        {foot}
      </table>
    </div>
  );
}
