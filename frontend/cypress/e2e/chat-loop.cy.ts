// Chat send -> tool chips -> board mutation -> diff card -> undo, plus the
// confirm-card flow.
//
// Runs only with CYPRESS_LIVE_LLM=1 (deselected otherwise). When it runs, the
// backend must hold a real provider key — no key means the spec fails loudly.

const live = Boolean(Cypress.env("LIVE_LLM"));

(live ? describe : describe.skip)("chat mutates the board (live agent)", () => {
  beforeEach(() => {
    cy.resetPlan();
    cy.visit("/planner");
    cy.get('[data-cy="term-column"]').should("have.length.greaterThan", 3);
  });

  it("a chat request adds a course to the board with a diff card, then undo reverts it", () => {
    cy.get('[data-cy="chat-input"]').type("Add CS 128 to my Fall 2026 semester.");
    cy.get('[data-cy="chat-send"]').click();

    cy.get('[data-cy="tool-chip"]', { timeout: 60000 }).should("exist");
    // Assistant bubble renders through react-markdown, not a raw text node —
    // even a plain-text reply gets wrapped in a real <p>.
    cy.get('[data-cy="assistant-message"]', { timeout: 60000 }).find("p").should("exist");
    cy.get('[data-cy="diff-card"]', { timeout: 60000 }).should("contain.text", "CS 128");
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]', { timeout: 60000 })
      .should("have.length.at.least", 1)
      .and("contain.text", "CS 128")
      // The agent's add op carries the real title/credits from the catalog —
      // must never render a bare {title: code} stub while this resolves.
      .and("contain.text", "Introduction to Computer Science II");

    cy.get('[data-cy="diff-undo"]').click();
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').should("have.length", 0);
  });

  it("only the newest diff card's Undo is enabled once a second batch lands", () => {
    cy.get('[data-cy="chat-input"]').type("Add CS 128 to my Fall 2026 semester.");
    cy.get('[data-cy="chat-send"]').click();
    cy.get('[data-cy="diff-card"]', { timeout: 60000 }).should("have.length", 1);

    cy.get('[data-cy="chat-input"]').type("Now add CS 173 to my Fall 2026 semester too.");
    cy.get('[data-cy="chat-send"]').click();
    cy.get('[data-cy="diff-card"]', { timeout: 60000 }).should("have.length", 2);

    // Older card: Undo disabled — undoing it out of order isn't allowed.
    cy.get('[data-cy="diff-card"]').eq(0).find('[data-cy="diff-undo"]').should("be.disabled");
    // Newest card: Undo enabled.
    cy.get('[data-cy="diff-card"]').eq(1).find('[data-cy="diff-undo"]').should("not.be.disabled").click();

    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]', { timeout: 60000 }).should(
      "contain.text",
      "CS 128",
    );
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').should("not.contain.text", "CS 173");

    // The now-oldest-remaining-undoable card is enabled after the newer one is gone.
    cy.get('[data-cy="diff-card"]').eq(0).find('[data-cy="diff-undo"]').should("not.be.disabled");
  });

  it("destructive requests stage a confirm card; accept applies, board animates", () => {
    // Seed two courses so a clear is destructive.
    cy.get('[data-term="Fall 2026"] [data-cy="add-course"]').click();
    cy.get('[data-cy="course-search"]').type("CS 128");
    cy.get('[data-cy="course-result"]').first().click();
    cy.get('[data-term="Fall 2026"] [data-cy="add-course"]').click();
    cy.get('[data-cy="course-search"]').type("CS 173");
    cy.get('[data-cy="course-result"]').first().click();
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').should("have.length", 2);

    cy.get('[data-cy="chat-input"]').type("Clear my Fall 2026 semester.");
    cy.get('[data-cy="chat-send"]').click();

    cy.get('[data-cy="confirm-card"]', { timeout: 60000 }).should("exist");
    // Nothing applied while staged.
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').should("have.length", 2);

    cy.get('[data-cy="confirm-accept"]').click();
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]', { timeout: 60000 }).should(
      "have.length",
      0,
    );
  });

  it("'Ask the advisor to fix' sends the violation to chat and the agent responds", () => {
    // Underload: soft violation from the manual add, surfaced as a banner
    // (board-loop.cy.ts covers the banner itself; this covers send-to-chat).
    cy.get('[data-term="Fall 2026"] [data-cy="add-course"]').click();
    cy.get('[data-cy="course-search"]').type("CS 128");
    cy.get('[data-cy="course-result"]').first().click();
    cy.get('[data-cy="violation-banner"]').should("contain.text", "full-time minimum");

    cy.get('[data-cy="fix-violations"]').click();
    cy.get('[data-cy="violation-banner"]').should("not.exist");

    cy.get('[data-cy="chat-pane"]').should("contain.text", "Fix these on my board");
    cy.get('[data-cy="tool-chip"], [data-cy="assistant-message"]', { timeout: 60000 }).should("exist");
  });
});
