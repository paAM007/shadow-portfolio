import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { SummaryText } from "./AiSummary";

describe("SummaryText", () => {
  it("renders headings, lists and bold, and never turns model text into HTML", () => {
    const { container } = render(
      <SummaryText text={"## How they decide\nBuys **quality** at a discount.\n- Banks\n- Telecom\n\n<img src=x onerror=alert(1)>"} />,
    );
    expect(screen.getByRole("heading", { name: "How they decide" })).toBeTruthy();
    expect(screen.getByText("quality").tagName).toBe("B");
    expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Banks", "Telecom"]);
    expect(container.querySelector("img")).toBeNull();
    expect(container.textContent).toContain("<img src=x onerror=alert(1)>");
  });
});
