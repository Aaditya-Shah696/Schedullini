import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";

import type { WhatIfPayload } from "../api/types";
import WhatIf from "./WhatIf";

const course = (code: string) => ({ code, title: `${code} title`, credits: 4 });
const FORM: WhatIfPayload = {
  baseline: {
    generated: false,
    added: [],
    finish: "Fall 2029",
    terms: [{ term: "Fall 2029", credits: 8, courses: [course("CS 225"), course("CS 341")] }],
    problems: [],
  },
  options: {
    planned: [{ ...course("CS 225"), term: "Fall 2029" }],
    taken: [{ ...course("CS 124"), term: "Fall 2025" }],
    away: ["Fall 2029"],
    max_credits: 18,
  },
  not_checked: ["Language Requirement"],
  scenario: null,
};
const LATER: WhatIfPayload["scenario"] = {
  possible: true,
  finish: "Fall 2030",
  extra_terms: 2,
  terms: [{ term: "Fall 2030", credits: 8, courses: [course("CS 225")] }],
  moved: [{ ...course("CS 341"), from: "Fall 2029", to: "Fall 2030" }],
  failed: { ...course("CS 225"), from: "Fall 2029", term: "Fall 2029", retake: "Spring 2030" },
};

type Body = { fail: string; away: string; max_credits: number | null };

/** Fake API: `answer` gets each request body. */
function open(answer: (body: Body) => { status?: number; body: unknown } | Promise<{ status?: number; body: unknown }>) {
  const bodies: Body[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (_path: string, init: RequestInit) => {
      const body = JSON.parse(init.body as string) as Body;
      bodies.push(body);
      const reply = await answer(body);
      return new Response(JSON.stringify(reply.body), { status: reply.status ?? 200 });
    }),
  );
  render(<WhatIf />, { wrapper: MemoryRouter });
  return bodies;
}

it("replans as soon as a setback is picked, and starts over", async () => {
  const bodies = open((b) => ({ body: { ...FORM, scenario: b.fail ? LATER : null } }));
  expect(await screen.findByText("Now: your last term is Fall 2029")).toBeVisible();
  expect(screen.getByText(/Not fully checked: Language Requirement/)).toBeVisible();

  fireEvent.change(screen.getByLabelText("I fail"), { target: { value: "CS 225" } });
  expect(await screen.findByText("You'd finish in Fall 2030, 2 terms later")).toBeVisible();
  const rows = within(screen.getByRole("table", { name: "What changes" })).getAllByRole("row");
  expect(rows.map((r) => r.textContent)).toEqual([
    "CourseNowWould be",
    "CS 225 CS 225 titleFall 2029 Retake in Spring 2030",
    "CS 341 CS 341 titleFall 2029 Fall 2030",
  ]);

  fireEvent.click(screen.getByRole("button", { name: "Start over" }));
  expect(await screen.findByText("Now: your last term is Fall 2029")).toBeVisible();
  expect(bodies.map((b) => b.fail)).toEqual(["", "CS 225", ""]);
});

it("offers only lighter loads, and says when nothing fits", async () => {
  const bodies = open((b) => ({ body: { ...FORM, scenario: b.max_credits ? { possible: false } : null } }));
  const load = await screen.findByLabelText("Each term I take");
  expect(within(load).getAllByRole("option").map((o) => (o as HTMLOptionElement).value)).toEqual([
    "", "17", "16", "15", "14", "13", "12",
  ]);
  fireEvent.change(load, { target: { value: "12" } });
  expect(await screen.findByText(/No plan fits/)).toBeVisible();
  expect(bodies.at(-1)!.max_credits).toBe(12);
});

it("ignores a slow answer to an earlier choice", async () => {
  let finishSlow = () => {};
  const slow = new Promise<void>((resolve) => (finishSlow = resolve));
  open(async (b) => {
    if (b.fail) await slow;
    const scenario = b.away ? { ...LATER, finish: "Spring 2031" } : b.fail ? LATER : null;
    return { body: { ...FORM, scenario } };
  });
  fireEvent.change(await screen.findByLabelText("I fail"), { target: { value: "CS 225" } });
  fireEvent.change(screen.getByLabelText("I fail"), { target: { value: "" } });
  fireEvent.change(screen.getByLabelText("I take off"), { target: { value: "Fall 2029" } });
  expect(await screen.findByText(/You'd finish in Spring 2031/)).toBeVisible();
  finishSlow();
  await new Promise((r) => setTimeout(r, 20));
  expect(screen.getByText(/You'd finish in Spring 2031/)).toBeVisible();
});

it("shows the server's reason when there's no plan to work from", async () => {
  open(() => ({ status: 400, body: { error: "malformed_input", message: "Fill in and save your details first." } }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Fill in and save your details first.");
});
