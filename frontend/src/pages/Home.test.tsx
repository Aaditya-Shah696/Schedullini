import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { authHeaders } from "../api/client";
import { demoSession } from "../auth/demo";
import { usePlanStore } from "../state/planStore";
import Home from "./Home";

type Reply = { status?: number; body: unknown };

function serve(replies: Record<string, Reply>) {
  const calls: { route: string; auth: string | undefined }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string, init: RequestInit) => {
      const route = `${init.method} ${path}`;
      calls.push({ route, auth: (init.headers as Record<string, string>).Authorization });
      const reply = replies[route] ?? { status: 500, body: {} };
      return new Response(JSON.stringify(reply.body), { status: reply.status ?? 200 });
    }),
  );
  return calls;
}

function show() {
  render(
    <MemoryRouter>
      <Routes>
        <Route path="/" element={<Home />} />
        <Route path="/planner" element={<p>planner page</p>} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("Home demo entry", () => {
  beforeEach(() => {
    demoSession.end();
    usePlanStore.getState().reset();
  });

  it("offers no demo when the server has it off", async () => {
    serve({ "GET /api/demo": { body: { enabled: false, majors: [] } } });
    show();
    expect(await screen.findByRole("link", { name: "Open my planner" })).toBeVisible();
    expect(screen.queryByText("Try the demo")).toBeNull();
  });

  it("starts a sample student, plans the degree, and opens the planner", async () => {
    const plan = { plan_version: 1, terms: [], transfer: [] };
    const calls = serve({
      "GET /api/demo": { body: { enabled: true, majors: ["Computer Science"] } },
      "POST /api/demo": { status: 201, body: { token: "demo.abc", major: "Computer Science" } },
      "POST /api/plan/generate": { body: { applied: true, plan_version: 1, violations: [], notes: [], unplaced: [] } },
      "GET /api/plan": { body: plan },
      "GET /api/plan/progress": { body: { violations: [] } },
    });
    show();
    (await screen.findByRole("button", { name: "Try the demo" })).click();

    expect(screen.queryByRole("link", { name: "Sign in" })).toBeNull(); // no accounts configured here
    expect(await screen.findByText("planner page")).toBeVisible();
    expect(calls.find((c) => c.route === "POST /api/plan/generate")?.auth).toBe("Bearer demo.abc");
    expect(usePlanStore.getState().plan).toEqual(plan);
  });

  it("says so when the demo can't start", async () => {
    serve({ "GET /api/demo": { body: { enabled: true, majors: [] } } });
    show();
    (await screen.findByRole("button", { name: "Try the demo" })).click();
    expect(await screen.findByRole("alert")).toHaveTextContent("couldn't start");
  });

  it("drops an expired demo session", async () => {
    demoSession.start("demo.old");
    serve({ "GET /api/plan": { status: 401, body: { error: "not_authenticated" } } });
    await usePlanStore.getState().fetchPlan();
    await waitFor(() => expect(demoSession.get()).toBeNull());
    expect((await authHeaders()).Authorization).toBeUndefined();
  });
});
