import { afterEach, describe, expect, it, vi } from "vitest";

import type { PlanOp, PlanPayload, ProgressPayload } from "../api/types";
import { applyOpsLocally, termKey, usePlanStore } from "./planStore";

const basePlan = (): PlanPayload => ({
  plan_id: 1,
  plan_version: 3,
  locked_terms: [],
  latest_undoable_event_id: null,
  transfer: [],
  terms: [
    {
      term: "Fall 2026",
      locked: false,
      credits: 7,
      cards: [
        { code: "CS 128", title: "Intro II", credits: 3, geneds: [] },
        { code: "CS 225", title: "Data Structures", credits: 4, geneds: [] },
      ],
    },
    { term: "Spring 2027", locked: false, credits: 0, cards: [] },
  ],
});

describe("applyOpsLocally", () => {
  it("moves a card between terms and adjusts credits", () => {
    const next = applyOpsLocally(basePlan(), [
      { op: "move", code: "CS 225", from_term: "Fall 2026", to_term: "Spring 2027" },
    ]);
    expect(next.terms[0].cards.map((c) => c.code)).toEqual(["CS 128"]);
    expect(next.terms[0].credits).toBe(3);
    expect(next.terms[1].cards.map((c) => c.code)).toEqual(["CS 225"]);
    expect(next.terms[1].credits).toBe(4);
  });

  it("adds into a brand-new term in sorted position", () => {
    const next = applyOpsLocally(basePlan(), [{ op: "add", code: "CS 233", term: "Fall 2027" }]);
    expect(next.terms.map((t) => t.term)).toEqual(["Fall 2026", "Spring 2027", "Fall 2027"]);
    expect(next.terms[2].cards[0].code).toBe("CS 233");
  });

  it("clears a term", () => {
    const next = applyOpsLocally(basePlan(), [{ op: "clear_term", term: "Fall 2026" }]);
    expect(next.terms[0].cards).toHaveLength(0);
    expect(next.terms[0].credits).toBe(0);
  });

  it("does not mutate the input plan", () => {
    const plan = basePlan();
    applyOpsLocally(plan, [{ op: "remove", code: "CS 128", term: "Fall 2026" }]);
    expect(plan.terms[0].cards).toHaveLength(2);
  });

  it("uses real title/credits/geneds carried on the op instead of a stub", () => {
    const next = applyOpsLocally(basePlan(), [
      { op: "add", code: "CS 233", term: "Fall 2027", title: "Computer Architecture", credits: 4, geneds: ["quant"] },
    ]);
    const card = next.terms[2].cards[0];
    expect(card).toEqual({ code: "CS 233", title: "Computer Architecture", credits: 4, geneds: ["quant"] });
    expect(next.terms[2].credits).toBe(4);
  });

  it("falls back to a {title: code} stub when an op arrives unenriched", () => {
    const next = applyOpsLocally(basePlan(), [{ op: "add", code: "CS 233", term: "Fall 2027" }]);
    expect(next.terms[2].cards[0]).toEqual({ code: "CS 233", title: "CS 233", credits: null, geneds: [] });
  });

  it("a move carries real card data even for a card not already cached locally", () => {
    const next = applyOpsLocally(basePlan(), [
      { op: "move", code: "CS 999", from_term: "Fall 2026", to_term: "Spring 2027", title: "New Course", credits: 3, geneds: [] },
    ]);
    expect(next.terms[1].cards).toEqual([{ code: "CS 999", title: "New Course", credits: 3, geneds: [] }]);
  });

  it("reorders a term's cards to match the given code order", () => {
    const next = applyOpsLocally(basePlan(), [
      { op: "reorder", term: "Fall 2026", codes: ["CS 225", "CS 128"] },
    ]);
    expect(next.terms[0].cards.map((c) => c.code)).toEqual(["CS 225", "CS 128"]);
    expect(next.terms[0].credits).toBe(7); // unchanged — pure re-sequencing
  });
});

describe("onPlanPatch (event-targeted undo)", () => {
  const patchOp: PlanOp = { op: "add", code: "CS 233", term: "Fall 2027", title: "Computer Architecture", credits: 4, geneds: [] };

  it("advances latest_undoable_event_id to the applied patch's own event_id", () => {
    usePlanStore.setState({ plan: { ...basePlan(), latest_undoable_event_id: null } });

    usePlanStore.getState().onPlanPatch({ plan_version: 4, ops: [patchOp], violations: [], event_id: 101, actor: "agent" });

    expect(usePlanStore.getState().plan?.latest_undoable_event_id).toBe(101);
  });

  it("a second batch's patch supersedes the first, so only the newest event stays undoable", () => {
    usePlanStore.setState({ plan: { ...basePlan(), latest_undoable_event_id: null } });

    usePlanStore.getState().onPlanPatch({ plan_version: 4, ops: [patchOp], violations: [], event_id: 101, actor: "agent" });
    expect(usePlanStore.getState().plan?.latest_undoable_event_id).toBe(101);

    usePlanStore
      .getState()
      .onPlanPatch({ plan_version: 5, ops: [{ op: "clear_term", term: "Fall 2027" }], violations: [], event_id: 102, actor: "agent" });

    expect(usePlanStore.getState().plan?.latest_undoable_event_id).toBe(102);
  });

  it("a version gap does not touch latest_undoable_event_id locally — a full refetch decides it", () => {
    usePlanStore.setState({ plan: { ...basePlan(), plan_version: 3, latest_undoable_event_id: 55 } });

    // plan_version jumps by 2 instead of 1 (a missed frame / concurrent actor).
    usePlanStore.getState().onPlanPatch({ plan_version: 6, ops: [patchOp], violations: [], event_id: 999, actor: "agent" });

    expect(usePlanStore.getState().plan?.latest_undoable_event_id).toBe(55);
  });
});

describe("fetchProgress stale flag", () => {
  const initialState = usePlanStore.getState();
  const progress: ProgressPayload = {
    plan_version: 3,
    degree_status: { status: "incomplete", incomplete: [], unverified: [] },
    total_credits: 12,
    required_credits: 120,
    requirements: [],
    violations: [],
  };

  afterEach(() => {
    usePlanStore.setState(initialState, true);
    vi.unstubAllGlobals();
  });

  it("clears progressStale on a successful fetch", async () => {
    usePlanStore.setState({ progressStale: true });
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify(progress), { status: 200 })),
    );

    await usePlanStore.getState().fetchProgress();

    expect(usePlanStore.getState().progressStale).toBe(false);
    expect(usePlanStore.getState().progress).toEqual(progress);
  });

  it("sets progressStale on a failed fetch, keeping the last-known progress", async () => {
    usePlanStore.setState({ progress, progressStale: false });
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ error: "internal_error", message: "boom" }), { status: 500 })),
    );

    await usePlanStore.getState().fetchProgress();

    expect(usePlanStore.getState().progressStale).toBe(true);
    expect(usePlanStore.getState().progress).toEqual(progress); // not cleared
  });
});

describe("termKey", () => {
  it("orders Spring < Summer < Fall within a year, then by year", () => {
    expect(termKey("Spring 2027")).toBeLessThan(termKey("Summer 2027"));
    expect(termKey("Summer 2027")).toBeLessThan(termKey("Fall 2027"));
    expect(termKey("Fall 2026")).toBeLessThan(termKey("Spring 2027"));
  });
});
