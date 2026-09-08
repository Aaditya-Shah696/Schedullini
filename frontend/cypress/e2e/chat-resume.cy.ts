// A conversation survives a page reload — resumeThread() picks the last
// thread this browser had open for this user back up, replaying its
// messages and diff cards.
//
// Gated like chat-loop.cy.ts (CYPRESS_LIVE_LLM=1) — resuming real content
// needs a real agent turn to have produced it.

const live = Boolean(Cypress.env("LIVE_LLM"));

(live ? describe : describe.skip)("chat resume across a reload (live agent)", () => {
  beforeEach(() => {
    cy.resetPlan();
    cy.visit("/planner");
    cy.get('[data-cy="term-column"]').should("have.length.greaterThan", 3);
  });

  it("reloading the page resumes the same thread, replaying messages and diff cards", () => {
    cy.get('[data-cy="chat-input"]').type("Add CS 128 to my Fall 2026 semester.");
    cy.get('[data-cy="chat-send"]').click();
    cy.get('[data-cy="diff-card"]', { timeout: 60000 }).should("have.length", 1);
    cy.get('[data-cy="assistant-message"]', { timeout: 60000 }).should("exist");

    cy.reload();
    cy.get('[data-cy="term-column"]').should("have.length.greaterThan", 3);

    // The same conversation comes back — not a blank "New conversation".
    cy.get('[data-cy="chat-pane"]').should("contain.text", "Add CS 128 to my Fall 2026 semester.");
    cy.get('[data-cy="assistant-message"]', { timeout: 15000 }).should("exist");
    cy.get('[data-cy="diff-card"]', { timeout: 15000 }).should("have.length", 1);
    // Board is a separate source of truth (GET /api/plan) untouched by the
    // reload — resumed diff card must reflect ACTUAL undo eligibility.
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').should("have.length.at.least", 1);
  });

  it("switching to a different thread via history, then reloading, resumes THAT thread", () => {
    cy.get('[data-cy="chat-input"]').type("Add CS 128 to my Fall 2026 semester.");
    cy.get('[data-cy="chat-send"]').click();
    cy.get('[data-cy="diff-card"]', { timeout: 60000 }).should("have.length", 1);

    cy.get('[data-cy="thread-history"]').click();
    cy.get('[data-cy="new-conversation"]').click();
    cy.get('[data-cy="chat-pane"]').should("contain.text", "Hi, I'm your planning advisor");

    cy.get('[data-cy="chat-input"]').type("What's left in my core requirements?");
    cy.get('[data-cy="chat-send"]').click();
    cy.get('[data-cy="assistant-message"]', { timeout: 60000 }).should("exist");
    cy.get('[data-cy="chat-pane"]').should("not.contain.text", "Add CS 128 to my Fall 2026 semester.");

    cy.reload();
    cy.get('[data-cy="term-column"]').should("have.length.greaterThan", 3);
    // Resumes the SECOND thread (most recently active), not the first.
    cy.get('[data-cy="chat-pane"]').should("contain.text", "What's left in my core requirements?");
    cy.get('[data-cy="chat-pane"]').should("not.contain.text", "Add CS 128 to my Fall 2026 semester.");
  });
});
