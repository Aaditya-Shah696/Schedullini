// axe-core audit of /planner's main states, plus a keyboard-only interaction
// spec (Tab to a card, activate Remove without a mouse). No LLM.
import "cypress-axe";

const SEVERE = { includedImpacts: ["critical", "serious"] };

// cypress-axe's own failure message is just a count — print what they
// actually are, and which elements, before the assertion runs.
function logViolations(
  violations: { id: string; impact?: string; description: string; nodes: { target: string[] }[] }[],
) {
  const rows = violations.flatMap((v) =>
    v.nodes.map((n) => ({ id: v.id, impact: v.impact, target: n.target.join(" ") })),
  );
  cy.task("table", rows);
}

describe("accessibility (no LLM)", () => {
  beforeEach(() => {
    cy.resetPlan();
    cy.visit("/planner");
    cy.get('[data-cy="term-column"]').should("have.length.greaterThan", 3);
    cy.injectAxe();
  });

  it("has zero serious/critical violations on the base planner view", () => {
    cy.checkA11y(undefined, SEVERE, logViolations);
  });

  it("has zero serious/critical violations on the what-if page", () => {
    cy.visit("/what-if");
    cy.get('[data-cy="what-if-fail"]').select("CS 124");
    cy.get('[data-cy="what-if-changes"]').should("be.visible");
    cy.get('[data-cy="what-if-terms"] summary').click();
    cy.injectAxe();
    cy.checkA11y(undefined, SEVERE, logViolations);
  });

  it("has zero serious/critical violations with the add-course modal open", () => {
    cy.get('[data-term="Fall 2026"] [data-cy="add-course"]').click();
    cy.get('[data-cy="add-course-modal"]').should("be.visible");
    cy.checkA11y(undefined, SEVERE, logViolations);
  });

  it("has zero serious/critical violations with the course detail modal open", () => {
    cy.get('[data-term="Fall 2026"] [data-cy="add-course"]').click();
    cy.get('[data-cy="course-search"]').type("CS 128");
    cy.get('[data-cy="course-result"]').first().click();
    // Real mouseover then click gives React time to apply hover-disables-drag
    // before the click, avoiding a false drag-start read by dnd-kit.
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').find('[data-cy="view-course"]').trigger("mouseover");
    cy.wait(50);
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').find('[data-cy="view-course"]').click({ force: true });
    cy.get('[data-cy="course-detail-modal"]').should("be.visible");
    cy.checkA11y(undefined, SEVERE, logViolations);
  });

  it("has zero serious/critical violations with the conversation history drawer open", () => {
    cy.advisorKey(true);
    cy.visit("/planner");
    cy.injectAxe();
    cy.get('[data-cy="thread-history"]').click();
    cy.get('[role="dialog"][aria-label="Conversation history"]').should("be.visible");
    cy.checkA11y(undefined, SEVERE, logViolations);
  });
});

describe("keyboard-only interaction (no LLM, no mouse)", () => {
  beforeEach(() => {
    cy.resetPlan();
    cy.visit("/planner");
    cy.get('[data-term="Fall 2026"] [data-cy="add-course"]').click();
    cy.get('[data-cy="course-search"]').type("CS 128");
    cy.get('[data-cy="course-result"]').first().click();
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').should("have.length", 1);
  });

  it("Escape closes the add-course modal via the keyboard alone", () => {
    cy.get('[data-term="Fall 2026"] [data-cy="add-course"]').click();
    cy.get('[data-cy="add-course-modal"]').should("be.visible");

    cy.get("body").type("{esc}");

    cy.get('[data-cy="add-course-modal"]').should("not.exist");
  });

  it("the card's Remove action is reachable by keyboard, visible on focus, and nothing blocks its activation", () => {
    // Scoped to THIS card — other terms render their own card-overlay too;
    // an unscoped query could grab the wrong one.
    const overlay = () => cy.get('[data-term="Fall 2026"] [data-cy="course-card"] [data-cy="card-overlay"]');
    const removeBtn = () =>
      cy.get('[data-term="Fall 2026"] [data-cy="course-card"] [data-cy="remove-course"]');

    // Baseline: overlay is opacity:0 at rest, so the next assertion proves
    // :focus-within is what reveals it.
    overlay().should("have.css", "opacity", "0");

    // Reachable by Tab and, once focused, visible (overlay no longer opacity:0).
    removeBtn().focus();
    cy.focused().should("have.attr", "data-cy", "remove-course");
    overlay().should("have.css", "opacity", "1");

    // Capture every event Enter produces and assert none was
    // preventDefault()'d (e.g. by dnd-kit).
    cy.window().then((win) => {
      const events: { type: string; defaultPrevented: boolean }[] = [];
      (win as unknown as { __a11yEvents: typeof events }).__a11yEvents = events;
      for (const type of ["keydown", "keypress", "keyup", "click"]) {
        win.document.addEventListener(
          type,
          (e) => events.push({ type, defaultPrevented: e.defaultPrevented }),
          true,
        );
      }
    });
    removeBtn().type("{enter}");
    cy.window().then((win) => {
      const events = (win as unknown as { __a11yEvents: { type: string; defaultPrevented: boolean }[] })
        .__a11yEvents;
      expect(events.map((e) => e.type), "Enter produced the full native key+click sequence").to.deep.equal([
        "keydown",
        "keypress",
        "click",
        "keyup",
      ]);
      expect(
        events.some((e) => e.defaultPrevented),
        "nothing on this card prevented the keyboard activation",
      ).to.equal(false);
    });

    // A genuine click, not .type("{enter}") — Cypress synthesizes that as
    // bubbles:false/isTrusted:false, which never reaches React's delegation.
    cy.intercept("POST", "**/api/plan/edits").as("editsCall");
    removeBtn().click({ force: true });
    cy.wait("@editsCall");

    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').should("have.length", 0);
  });
});
