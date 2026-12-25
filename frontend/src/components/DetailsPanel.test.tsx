import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { StrictMode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Me } from "../api/types";
import { currentTerm, futureTerms, nextTerm, pastTerms } from "../utils/terms";
import DetailsPanel from "./DetailsPanel";

const NEW_STUDENT: Me = {
  user_id: "u",
  major: null,
  start_term: null,
  grad_term: null,
  max_credits: 18,
  completed: [],
  chat_available: false,
};

type Reply = { status?: number; body: unknown };

/** Fake API. Returns the bodies posted to /api/me. */
function serve(me: Partial<Me>, replies: Record<string, Reply> = {}) {
  const saves: Record<string, unknown>[] = [];
  const saved = { ...NEW_STUDENT, ...me };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string, init: RequestInit) => {
      const route = `${init.method} ${path}`;
      if (route === "POST /api/me") saves.push(JSON.parse(init.body as string));
      const reply = replies[route] ?? {
        "GET /api/me": { body: saved },
        "POST /api/me": { body: { ...saved, ...saves.at(-1), completed: saved.completed } },
        "GET /api/catalog/majors": { body: { majors: [{ name: "Computer Science" }, { name: "Other" }] } },
        "GET /api/plan": { body: { plan_version: 1, terms: [], transfer: [] } },
        "GET /api/plan/progress": { body: { violations: [] } },
      }[route] ?? { status: 500, body: {} };
      return new Response(JSON.stringify(reply.body), { status: reply.status ?? 200 });
    }),
  );
  return saves;
}

describe("DetailsPanel", () => {
  beforeEach(() => localStorage.clear());

  it("fills in sensible choices for a new student and saves them", async () => {
    const saves = serve({});
    render(<DetailsPanel />);
    fireEvent.change(await screen.findByLabelText("Major"), { target: { value: "Other" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByText(/^Saved\./)).toBeVisible();
    const start = nextTerm(currentTerm());
    expect(saves).toEqual([
      { major: "Other", start_term: start, grad_term: futureTerms(start)[7], max_credits: 18, completed: {}, transcript_id: "" },
    ]);
    expect(screen.getByText(/The AI advisor is off/)).toBeVisible();
  });

  it("keeps what you've changed when an abandoned load finishes late", async () => {
    serve({ completed: [{ code: "CS 124", term: "" }] });
    const reply = vi.mocked(fetch).getMockImplementation()!;
    const slow: (() => void)[] = [];
    let loads = 0;
    vi.mocked(fetch).mockImplementation(async (path, init) => {
      // StrictMode loads twice; hold back the first, abandoned one
      if (path === "/api/me" && ++loads === 1) await new Promise<void>((resolve) => slow.push(resolve));
      return reply(path, init);
    });
    render(<DetailsPanel />, { wrapper: StrictMode });
    fireEvent.click(await screen.findByRole("button", { name: "Remove CS 124" }));
    await act(async () => {
      slow.forEach((finish) => finish());
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(screen.queryByRole("button", { name: "Remove CS 124" })).toBeNull();
  });

  it("edits and removes completed courses", async () => {
    const saves = serve({ completed: [{ code: "CS 124", term: "Fall 2010" }, { code: "MATH 221", term: "" }] });
    render(<DetailsPanel />);
    expect(await screen.findByLabelText("When you took CS 124")).toHaveValue("Fall 2010"); // older than the list
    fireEvent.change(screen.getByLabelText("When you took CS 124"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Remove MATH 221" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(saves[0]?.completed).toEqual({ "CS 124": "" }));
  });

  it("adds what a transcript lists, and saves nothing until asked", async () => {
    const draft = { terms: { "Fall 2025": ["CS 124", "ZZ 999"] }, unknown_codes: ["ZZ 999"], warnings: [] };
    const saves = serve(
      { completed: [{ code: "CS 124", term: "" }] },
      { "POST /api/transcripts": { status: 201, body: { id: "t1", status: "parsed", draft } } },
    );
    const { container } = render(<DetailsPanel />);
    await screen.findByLabelText("Major");
    fireEvent.change(container.querySelector("input[type=file]")!, {
      target: { files: [new File(["%PDF-"], "t.pdf", { type: "application/pdf" })] },
    });
    expect(await screen.findByText(/Found 2 courses.*doesn't have ZZ 999/)).toBeVisible();
    expect(saves).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(saves[0]).toMatchObject({ transcript_id: "t1", completed: { "CS 124": "Fall 2025", "ZZ 999": "Fall 2025" } }),
    );
  });

  it("shows why the server refused and keeps the form", async () => {
    serve({}, { "POST /api/me": { status: 400, body: { error: "malformed_input", message: "too soon" } } });
    render(<DetailsPanel />);
    fireEvent.click(await screen.findByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("too soon");
    expect(screen.getByLabelText("Major")).toBeVisible();
  });
});

describe("terms", () => {
  it("lists terms around today", () => {
    expect(currentTerm(new Date("2026-12-25T12:00:00Z"))).toBe("Fall 2026");
    expect(currentTerm(new Date("2027-06-10T12:00:00Z"))).toBe("Summer 2027");
    expect(nextTerm("Fall 2026")).toBe("Spring 2027");
    expect(nextTerm("Summer 2027")).toBe("Fall 2027");
    expect(futureTerms("Fall 2026", "", 1)).toEqual(["Fall 2026", "Spring 2027", "Fall 2027"]);
    expect(pastTerms("Spring 2027", "Fall 2020", 1)).toEqual([
      "Spring 2027", "Fall 2026", "Summer 2026", "Spring 2026", "Fall 2020",
    ]);
  });
});
