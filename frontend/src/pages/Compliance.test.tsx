import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, expect, test, vi } from "vitest";
import type { ComplianceQueue, Me } from "../api/types";

const post = vi.fn();
vi.mock("../api/client", () => ({ post: (...a: unknown[]) => post(...a) }));

let roles: Me["roles"] = ["compliance"];
const queue: ComplianceQueue = {
  as_of: "2026-12-17",
  sla_days: 5,
  counts: { pending: 1, pending_overrides: 1, pending_breaches: 0, late: 1, action_required: 0, escalated: 1, overdue_breaches: 1, total: 2 },
  items: [
    {
      kind: "override", id: "P-02-0007", portfolio_id: "p2", code: "P-02", participant: "Asha Rao", on: "2026-12-10",
      title: "Buy Betwa Bank", detail: "Single-name cap breached for a quarter while the merger closes.", thesis: "Merger arbitrage",
      order_status: "filled", rules: [{ name: "Single issuer", limit: "0.08", direction: "max", before: "0.06", after: "0.091", subject: "Betwa Bank" }],
      overdue: false, open: true, review: null, waiting_days: 7, late: true,
    },
    {
      kind: "breach", id: "12", portfolio_id: "p3", code: "P-03", participant: "Vikram", on: "2026-11-01", title: "Sector cap (house limit)",
      detail: "Banks", worst_value: 0.32, limit: 0.3, severity: "soft", cure_by: "2026-12-01", closed_on: null, overdue: true, open: true,
      review: { id: 1, decision: "escalated", comment: "Sent to the CIO for a decision.", reviewer: "Meera", at: "2026-12-02T05:30:00Z", history: [] },
      waiting_days: null, late: false,
    },
  ],
};
vi.mock("../api/hooks", () => ({
  useCompliance: () => ({ data: queue, isLoading: false, error: null }),
  useMe: () => ({ data: { id: "u", name: "Meera", subject: "s", roles, portfolios: [], cohorts: [] } }),
}));

const { CompliancePage } = await import("./Compliance");

function show() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={["/compliance/c1"]}>
        <Routes><Route path="/compliance/:cid" element={<CompliancePage />} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  post.mockReset();
  roles = ["compliance"];
});

test("lists what awaits a decision and needs a decision plus a real reason before recording", async () => {
  post.mockResolvedValue({ id: 9 });
  show();
  expect(screen.getByText("Buy Betwa Bank")).toBeInTheDocument();
  expect(screen.getByText("Waiting 7 days, late")).toBeInTheDocument();
  expect(screen.queryByText("Sector cap (house limit)")).not.toBeInTheDocument(); // already decided
  fireEvent.click(screen.getByRole("button", { name: "Review" }));
  const record = screen.getByRole("button", { name: "Record decision" });
  expect(record).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Accepted" }));
  fireEvent.change(screen.getByRole("textbox"), { target: { value: "too short" } });
  expect(record).toBeDisabled();
  fireEvent.change(screen.getByRole("textbox"), { target: { value: "Rationale holds; cure within the quarter." } });
  expect(record).toBeEnabled();
  fireEvent.click(record);
  await waitFor(() => expect(post).toHaveBeenCalledWith("/compliance/reviews", {
    kind: "override", subject_id: "P-02-0007", decision: "accepted", comment: "Rationale holds; cure within the quarter.",
  }));
});

test("follow-up shows escalations, overdue breaches and late reviews; leadership can read but not decide", () => {
  roles = ["reviewer"];
  show();
  expect(screen.getByText(/only the compliance team can record them/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Needs follow-up" }));
  expect(screen.getByText("Sector cap (house limit)")).toBeInTheDocument();
  expect(screen.getByText("Past its cure date")).toBeInTheDocument();
  expect(screen.getByText("Buy Betwa Bank")).toBeInTheDocument(); // late reviews need follow-up too
  fireEvent.click(screen.getAllByRole("button", { name: "Details" })[1]!);
  expect(screen.queryByRole("button", { name: "Record decision" })).not.toBeInTheDocument();
});
