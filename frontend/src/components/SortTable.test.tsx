import { expect, test } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { SortTable, type Col } from "./SortTable";

interface R { id: string; name: string; ret: number | null }
const rows: R[] = [
  { id: "a", name: "Alpha", ret: 0.02 },
  { id: "b", name: "Beta", ret: null },
  { id: "c", name: "Gamma", ret: 0.05 },
];
const cols: Col<R>[] = [
  { key: "name", label: "Name", value: (r) => r.name, render: (r) => r.name },
  { key: "ret", label: "Return", value: (r) => r.ret, render: (r) => String(r.ret ?? "—") },
];
const names = () => within(screen.getByRole("table")).getAllByRole("rowheader").map((c) => c.textContent);

test("sorts by a column, puts missing values last and reports the order to assistive tech", () => {
  render(<SortTable rows={rows} cols={cols} rowKey={(r) => r.id} />);
  expect(names()).toEqual(["Alpha", "Beta", "Gamma"]);
  fireEvent.click(screen.getByRole("button", { name: /Return/ }));
  expect(names()).toEqual(["Gamma", "Alpha", "Beta"]);
  expect(screen.getByRole("columnheader", { name: /Return/ })).toHaveAttribute("aria-sort", "descending");
  fireEvent.click(screen.getByRole("button", { name: /Return/ }));
  expect(names()).toEqual(["Alpha", "Gamma", "Beta"]);
});
