import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import StagedDiff from "./StagedDiff";

describe("StagedDiff", () => {
  it("renders an apply_edits ops list", () => {
    render(
      <StagedDiff
        stagedDiff={{
          ops: [
            { op: "add", code: "CS 225", term: "Fall 2026" },
            { op: "move", code: "CS 128", from_term: "Fall 2026", to_term: "Spring 2027" },
            { op: "clear_term", term: "Summer 2027" },
          ],
        }}
      />,
    );

    const items = screen.getAllByRole("listitem");
    expect(items.map((li) => li.textContent)).toEqual([
      "add CS 225 (Fall 2026)",
      "CS 128: Fall 2026 → Spring 2027",
      "cleared Summer 2027",
    ]);
  });

  it("renders a generate_plan replaced-terms list", () => {
    render(<StagedDiff stagedDiff={{ replaces_terms: ["Fall 2026", "Spring 2027"] }} />);

    expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Fall 2026", "Spring 2027"]);
  });

  it("shows an explicit empty state when generate_plan has nothing to replace", () => {
    render(<StagedDiff stagedDiff={{ replaces_terms: [] }} />);

    expect(screen.getByText("No unlocked terms to replace.")).toBeInTheDocument();
    expect(screen.queryByRole("list")).not.toBeInTheDocument();
  });

  it("renders a transcript_confirm course list grouped by term, including transfer credit", () => {
    render(
      <StagedDiff
        stagedDiff={{
          transcript_id: "t1",
          courses: { "Fall 2024": ["CS 124", "MATH 220"], "": ["AP CALC"] },
        }}
      />,
    );

    expect(screen.getByText("Fall 2024")).toBeInTheDocument();
    expect(screen.getByText("CS 124")).toBeInTheDocument();
    expect(screen.getByText("MATH 220")).toBeInTheDocument();
    expect(screen.getByText("Transfer credit")).toBeInTheDocument();
    expect(screen.getByText("AP CALC")).toBeInTheDocument();
  });

  it("highlights only the codes the caller flags as unknown", () => {
    render(
      <StagedDiff
        stagedDiff={{ transcript_id: "t1", courses: { "Fall 2024": ["CS 124", "XX 999"] } }}
        unknownCodes={new Set(["XX 999"])}
      />,
    );

    const known = screen.getByText("CS 124");
    const unknown = screen.getByText("XX 999");
    expect(getComputedStyle(known).fontWeight).not.toBe("600");
    expect(getComputedStyle(unknown).fontWeight).toBe("600");
  });

  it("renders nothing (not a crash) for an unrecognized staged_diff shape", () => {
    const { container } = render(<StagedDiff stagedDiff={{ something_else: true }} />);
    expect(container).toBeEmptyDOMElement();
  });
});
