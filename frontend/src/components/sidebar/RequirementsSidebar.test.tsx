import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { ProgressPayload, RequirementProgress } from "../../api/types";
import { usePlanStore } from "../../state/planStore";
import RequirementsSidebar from "./RequirementsSidebar";

const initial = usePlanStore.getState();
afterEach(() => usePlanStore.setState(initial, true));

function req(label: string, status: RequirementProgress["status"], computed = true): RequirementProgress {
  return {
    key: label, label, kind: "course_list", computed, status, complete: computed && status !== "incomplete",
    needed: { courses: 1, credits: 3 }, satisfied_by: [], remaining: { courses: status === "incomplete" ? 1 : 0, credits: 0 },
    remaining_courses: [], candidate_count: 0, unmodeled_note: status === "unverified" ? "Ask about this." : "", note: "",
  };
}

function show(degree_status: ProgressPayload["degree_status"], requirements: RequirementProgress[]) {
  usePlanStore.setState({
    progress: { plan_version: 1, degree_status, total_credits: 120, required_credits: 120, requirements, violations: [] },
  });
  render(<RequirementsSidebar />);
}

describe("RequirementsSidebar", () => {
  it("never ticks a requirement that has an unchecked rule", () => {
    show({ status: "unverified", incomplete: [], unverified: ["Electives", "Language"] }, [
      req("Core", "met"),
      req("Electives", "unverified"),
      req("Language", "unverified", false),
    ]);

    expect(screen.getAllByText("✓")).toHaveLength(1);
    expect(screen.getAllByText("?")).toHaveLength(2);
    expect(screen.getByText(/Everything this app can check is met\. Confirm 2 more/)).toBeInTheDocument();
    expect(screen.queryByText(/Every requirement is met/)).not.toBeInTheDocument();
  });

  it("counts gaps and unconfirmed requirements separately", () => {
    show({ status: "incomplete", incomplete: ["Core"], unverified: ["Language"] }, [
      req("Core", "incomplete"),
      req("Language", "unverified", false),
    ]);

    expect(screen.getByText("1 not met yet, and 1 this app can't confirm (marked ?).")).toBeInTheDocument();
    expect(screen.getByText(/needs 1 course/)).toBeInTheDocument();
  });
});
