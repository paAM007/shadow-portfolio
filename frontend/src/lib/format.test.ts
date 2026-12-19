import { describe, expect, it } from "vitest";
import { cr, crore, date, pct, pp, ratio, rupees } from "./format";

describe("format", () => {
  it("formats percentages with a true minus and optional sign", () => {
    expect(pct(0.01234, 2, true)).toBe("+1.23%");
    expect(pct(-0.05)).toBe("−5.0%");
    expect(pct(null)).toBe("—");
    expect(pp(0.004)).toBe("+0.4 pp");
  });
  it("formats crores with Indian grouping", () => {
    expect(crore(253_000_000_000)).toBe("₹25,300.0 Cr");
    expect(cr(-1_234_567_890_000)).toBe("−1,23,456.8");
    expect(rupees(4_500_000)).toBe("₹45.00 lakh");
  });
  it("formats ratios with a true minus, never a hyphen", () => {
    expect(ratio(-0.4812)).toBe("−0.48");
    expect(ratio(1.3)).toBe("1.30");
    expect(ratio(NaN)).toBe("—");
  });
  it("formats dates without time-zone drift", () => {
    expect(date("2026-12-17")).toBe("17 Dec 2026");
    expect(date("2026-05-01", false)).toBe("1 May");
  });

  it("dates a timestamp in IST, not UTC", () => {
    expect(date("2026-12-19T21:50:00Z")).toBe("20 Dec 2026"); // 3:20 am IST
    expect(date("2026-12-19T18:00:00+00:00")).toBe("19 Dec 2026"); // 11:30 pm IST
  });
});
