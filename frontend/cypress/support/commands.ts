/// <reference types="cypress" />

// Shared helpers for the Schedullini E2E suites.

export interface PlanTerm {
  term: string;
  locked: boolean;
  cards: { code: string }[];
}

const apiHeaders = () => ({
  "Content-Type": "application/json",
  "X-Dev-User-Id": Cypress.env("DEV_USER_ID") as string,
});

/** Reset the dev user: the details the specs expect, and an empty board. */
Cypress.Commands.add("resetPlan", () => {
  const api = Cypress.env("API_URL") as string;
  cy.request({
    method: "POST",
    url: `${api}/api/me`,
    headers: apiHeaders(),
    body: {
      major: "Computer Science",
      start_term: "Fall 2026",
      grad_term: "Spring 2030",
      max_credits: 18,
      completed: { "CS 124": "Spring 2026", "MATH 221": "" },
    },
  });
  cy.request({ url: `${api}/api/plan`, headers: apiHeaders() }).then((resp) => {
    const terms = (resp.body.terms as PlanTerm[]) ?? [];
    const ops = terms
      .filter((t) => !t.locked && t.cards.length > 0)
      .map((t) => ({ op: "clear_term", term: t.term }));
    if (ops.length === 0) return;
    cy.request({
      method: "POST",
      url: `${api}/api/plan/edits`,
      headers: apiHeaders(),
      body: { ops },
    })
      .its("status")
      .should("eq", 200);
  });
});

/** Make the page think the server has, or lacks, a key for the AI advisor. */
Cypress.Commands.add("advisorKey", (present: boolean) => {
  cy.intercept("GET", "**/api/me", (req) => {
    req.continue((res) => {
      res.body.chat_available = present;
    });
  });
});

/** dnd-kit drag via real pointer events — its PointerSensor listens on
 * pointerdown/move/up, which Cypress's built-in drag helpers don't fire.
 * Events are stepped with small waits so collision detection runs per move. */
Cypress.Commands.add(
  "dndDrag",
  { prevSubject: "element" },
  (subject: JQuery<HTMLElement>, targetSelector: string) => {
    const source = subject[0];
    const rect = source.getBoundingClientRect();
    const startX = rect.x + rect.width / 2;
    const startY = rect.y + rect.height / 2;
    const pointer = { button: 0, isPrimary: true, pointerId: 1, pointerType: "mouse", force: true };

    cy.get(targetSelector).then(($target) => {
      const t = $target[0].getBoundingClientRect();
      const endX = t.x + t.width / 2;
      const endY = t.y + t.height / 2;

      cy.wrap(source).trigger("pointerdown", { ...pointer, clientX: startX, clientY: startY });
      cy.wait(50); // let the sensor activate and attach document listeners
      const steps = 6;
      for (let i = 1; i <= steps; i++) {
        const x = startX + ((endX - startX) * i) / steps;
        const y = startY + ((endY - startY) * i) / steps;
        cy.document().trigger("pointermove", { ...pointer, clientX: x, clientY: y });
        cy.wait(30);
      }
      cy.document().trigger("pointerup", { ...pointer, clientX: endX, clientY: endY });
    });
  },
);

declare global {
  // eslint-disable-next-line @typescript-eslint/no-namespace
  namespace Cypress {
    interface Chainable {
      resetPlan(): Chainable<void>;
      advisorKey(present: boolean): Chainable<void>;
      dndDrag(targetSelector: string): Chainable<void>;
    }
  }
}
