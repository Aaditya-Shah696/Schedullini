// Typed error handling on the board — each scenario stubs a single HTTP
// response via cy.intercept. No LLM, so no live-LLM gate needed.

describe("board error handling (transport stubs, no LLM)", () => {
  beforeEach(() => {
    cy.resetPlan();
    cy.visit("/planner");
    cy.get('[data-cy="term-column"]').should("have.length.greaterThan", 3);
  });

  it("a stale version_conflict on add refetches the plan before toasting", () => {
    cy.intercept("POST", "**/api/plan/edits", {
      statusCode: 409,
      body: { error: "version_conflict", message: "plan is at version 7, you supplied 3" },
    }).as("editsConflict");
    cy.intercept("GET", "**/api/plan").as("getPlan");

    cy.get('[data-term="Fall 2026"] [data-cy="add-course"]').click();
    cy.get('[data-cy="course-search"]').type("CS 128");
    cy.get('[data-cy="course-result"]').first().click();

    cy.wait("@editsConflict");
    cy.wait("@getPlan"); // Board.tsx refetches BEFORE showing the toast
    cy.get('[data-cy="toast"]').should("contain.text", "refreshed");
  });

  it("a hard violation on add shows the server's own violation detail", () => {
    cy.intercept("POST", "**/api/plan/edits", {
      statusCode: 422,
      body: {
        error: "hard_violation",
        message: "rejected",
        violations: [{ type: "duplicate_placement", severity: "hard", subject: "CS 124", detail: "CS 124 is already completed" }],
      },
    }).as("editsRejected");

    cy.get('[data-term="Fall 2026"] [data-cy="add-course"]').click();
    cy.get('[data-cy="course-search"]').type("CS 128");
    cy.get('[data-cy="course-result"]').first().click();

    cy.wait("@editsRejected");
    cy.get('[data-cy="toast"]').should("contain.text", "CS 124 is already completed");
    // Nothing applied — the batch was rejected, not silently retried.
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').should("have.length", 0);
  });

  it("undo's version_conflict also refetches before toasting", () => {
    cy.intercept("POST", "**/api/plan/undo", {
      statusCode: 409,
      body: { error: "version_conflict", message: "plan is at version 9, you supplied 3" },
    }).as("undoConflict");
    cy.intercept("GET", "**/api/plan").as("getPlan");

    cy.get('[data-cy="undo"]').click();

    cy.wait("@undoConflict");
    cy.wait("@getPlan");
    cy.get('[data-cy="toast"]').should("contain.text", "refreshed");
  });

  it("a failed course detail lookup toasts instead of silently doing nothing", () => {
    cy.get('[data-term="Fall 2026"] [data-cy="add-course"]').click();
    cy.get('[data-cy="course-search"]').type("CS 128");
    cy.get('[data-cy="course-result"]').first().click();
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').should("have.length", 1);

    cy.intercept("GET", "**/api/catalog/courses/CS%20128", {
      statusCode: 500,
      body: { error: "internal_error", message: "catalog lookup failed" },
    }).as("viewFail");

    // Real mouseover then click gives React time to apply hover-disables-drag
    // before the click, avoiding a false drag-start read by dnd-kit.
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').find('[data-cy="view-course"]').trigger("mouseover");
    cy.wait(50);
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]')
      .find('[data-cy="view-course"]')
      .click({ force: true });

    cy.wait("@viewFail");
    cy.get('[data-cy="toast"]').should("contain.text", "catalog lookup failed");
    cy.get('[data-cy="course-detail-modal"]').should("not.exist");
  });

  it("a failed course search shows an error instead of a misleading 'no matches'", () => {
    cy.intercept("GET", "**/api/catalog/courses?*", {
      statusCode: 500,
      body: { error: "internal_error", message: "search is temporarily unavailable" },
    }).as("searchFail");

    cy.get('[data-term="Fall 2026"] [data-cy="add-course"]').click();
    cy.get('[data-cy="course-search"]').type("CS 128");

    cy.wait("@searchFail");
    cy.contains("search is temporarily unavailable").should("exist");
    cy.get('[data-cy="course-result"]').should("not.exist");
  });
});
