// Full no-LLM board loop: add via modal -> instant deterministic badge ->
// sidebar updates -> hard violation rejected with a toast -> drag moves a
// course -> undo reverts. No agent, no API key.

describe("board loop (no LLM)", () => {
  beforeEach(() => {
    cy.resetPlan();
    cy.visit("/planner");
    cy.get('[data-cy="term-column"]').should("have.length.greaterThan", 3);
  });

  it("adds a course via the modal and shows real catalog data", () => {
    cy.get('[data-cy="plan-version"]')
      .invoke("text")
      .then((before) => {
        cy.get('[data-term="Fall 2026"] [data-cy="add-course"]').click();
        cy.get('[data-cy="course-search"]').type("CS 128");
        cy.get('[data-cy="course-result"]').first().should("contain.text", "CS 128").click();

        cy.get('[data-term="Fall 2026"] [data-cy="course-card"]')
          .should("have.length", 1)
          .and("contain.text", "CS 128")
          .and("contain.text", "Introduction to Computer Science II"); // real title, not fabricated
        cy.get('[data-cy="plan-version"]').invoke("text").should("not.eq", before);
      });
  });

  it("renders a deterministic underload badge on the term immediately", () => {
    cy.get('[data-term="Fall 2026"] [data-cy="add-course"]').click();
    cy.get('[data-cy="course-search"]').type("CS 128");
    cy.get('[data-cy="course-result"]').first().click();
    // 3 credits < 12 minimum -> red credit chip carries the violation detail.
    cy.get('[data-term="Fall 2026"] [data-cy="term-credits"]')
      .should("contain.text", "3 credits")
      .and("have.attr", "title")
      .and("match", /full-time minimum/);
    // Underload is a SOFT violation — the edit still applies, banner
    // surfaces it. The "ask advisor" send-to-chat path is covered in
    // chat-loop.cy.ts (live-gated), not here.
    cy.get('[data-cy="violation-banner"]')
      .should("contain.text", "full-time minimum")
      .find('[aria-label="Dismiss"]')
      .click();
    cy.get('[data-cy="violation-banner"]').should("not.exist");
  });

  it("updates the requirements sidebar live after an add", () => {
    cy.get('[data-cy="requirements-sidebar"]')
      .invoke("text")
      .then((before) => {
        cy.get('[data-term="Fall 2026"] [data-cy="add-course"]').click();
        cy.get('[data-cy="course-search"]').type("CS 128");
        cy.get('[data-cy="course-result"]').first().click();
        cy.get('[data-cy="course-card"]').should("exist");
        cy.get('[data-cy="requirements-sidebar"]').invoke("text").should("not.eq", before);
      });
  });

  it("rejects a hard violation with a toast and applies nothing", () => {
    // CS 124 is already completed -> duplicate_placement, whole batch rejected.
    cy.get('[data-term="Spring 2027"] [data-cy="add-course"]').click();
    cy.get('[data-cy="course-search"]').type("CS 124");
    cy.get('[data-cy="course-result"]').first().click();
    cy.get('[data-cy="toast"]').should("contain.text", "CS 124");
    cy.get('[data-term="Spring 2027"] [data-cy="course-card"]').should("have.length", 0);
  });

  it("drags a course between terms through dnd-kit", () => {
    cy.get('[data-term="Fall 2026"] [data-cy="add-course"]').click();
    cy.get('[data-cy="course-search"]').type("CS 128");
    cy.get('[data-cy="course-result"]').first().click();
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').should("have.length", 1);

    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').dndDrag('[data-term="Spring 2027"]');

    cy.get('[data-term="Spring 2027"] [data-cy="course-card"]', { timeout: 8000 })
      .should("have.length", 1)
      .and("contain.text", "CS 128");
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').should("have.length", 0);
  });

  it("undo reverts the last change", () => {
    cy.get('[data-term="Fall 2026"] [data-cy="add-course"]').click();
    cy.get('[data-cy="course-search"]').type("CS 128");
    cy.get('[data-cy="course-result"]').first().click();
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').should("have.length", 1);

    cy.get('[data-cy="undo"]').click();
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').should("have.length", 0);
  });

  it("undo is targeted — two edits, one undo reverts only the most recent", () => {
    cy.get('[data-term="Fall 2026"] [data-cy="add-course"]').click();
    cy.get('[data-cy="course-search"]').type("CS 128");
    cy.get('[data-cy="course-result"]').first().click();
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').should("have.length", 1);

    cy.get('[data-term="Fall 2026"] [data-cy="add-course"]').click();
    cy.get('[data-cy="course-search"]').type("CS 173");
    cy.get('[data-cy="course-result"]').first().click();
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').should("have.length", 2);

    cy.get('[data-cy="undo"]').click();
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]')
      .should("have.length", 1)
      .and("contain.text", "CS 128"); // the FIRST add survives — only the second was undone

    cy.get('[data-cy="undo"]').click();
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').should("have.length", 0);
  });

  it("locked completed terms offer no add button and keep their cards", () => {
    cy.get('[data-term="Spring 2026"]').within(() => {
      cy.contains("completed");
      cy.get('[data-cy="add-course"]').should("not.exist");
      cy.get('[data-cy="course-card"]').should("have.length.at.least", 1);
    });
  });
});

// Loading states get their own describe block — need control over the FIRST
// GET /api/plan of the visit, which the shared beforeEach above waits out.
describe("board loading states (no LLM)", () => {
  beforeEach(() => {
    cy.resetPlan();
    cy.clearLocalStorage(); // no cached plan carried over from another test
  });

  it("shows skeleton columns on a cold load with nothing cached yet", () => {
    cy.intercept("GET", "**/api/plan", (req) => {
      req.on("response", (res) => res.setDelay(600));
    }).as("getPlanSlow");

    cy.visit("/planner");
    cy.get('[data-cy="board-skeleton"]').should("exist");
    cy.get('[data-cy="term-column"]').should("not.exist");

    cy.wait("@getPlanSlow");
    cy.get('[data-cy="term-column"]', { timeout: 10000 }).should("have.length.greaterThan", 3);
    cy.get('[data-cy="board-skeleton"]').should("not.exist");
  });

  it("shows a refreshing pill (not the skeleton) when a cached plan refetches", () => {
    cy.visit("/planner"); // fast, uncached first load -> populates the cache
    cy.get('[data-cy="term-column"]').should("have.length.greaterThan", 3);

    cy.intercept("GET", "**/api/plan", (req) => {
      req.on("response", (res) => res.setDelay(600));
    }).as("getPlanSlow");
    cy.reload();

    // Cached plan renders immediately — real board, not the skeleton — while
    // the slow refetch is still in flight.
    cy.get('[data-cy="term-column"]').should("have.length.greaterThan", 3);
    cy.get('[data-cy="board-skeleton"]').should("not.exist");
    cy.get('[data-cy="refreshing-pill"]').should("exist");

    cy.wait("@getPlanSlow");
    cy.get('[data-cy="refreshing-pill"]').should("not.exist");
  });
});
