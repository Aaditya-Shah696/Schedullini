// The mobile tab switcher (details or chat/board) that Planner.tsx renders under 900px
// — desktop specs never exercise this layout. No LLM.

describe("mobile tab switcher (no LLM)", () => {
  beforeEach(() => {
    cy.advisorKey(false);
    cy.resetPlan();
    cy.viewport("iphone-x");
    cy.visit("/planner");
    cy.get('[data-cy="term-column"]').should("have.length.greaterThan", 3);
  });

  it("defaults to the board tab, with the side panel hidden", () => {
    cy.get('[data-cy="mobile-tab-board"]').should("have.attr", "aria-pressed", "true");
    cy.get('[data-cy="mobile-tab-chat"]').should("have.attr", "aria-pressed", "false");
    cy.get('[data-cy="details-panel"]').should("not.be.visible");
    cy.get('[data-cy="term-column"]').first().should("be.visible");
  });

  it("switching tabs shows the details form and hides the board", () => {
    cy.get('[data-cy="mobile-tab-chat"]').click();

    cy.get('[data-cy="mobile-tab-chat"]').should("have.attr", "aria-pressed", "true");
    cy.get('[data-cy="details-panel"]').should("be.visible");
    cy.get('[data-cy="save-details"]').should("exist");
    cy.get('[data-cy="term-column"]').first().should("not.be.visible");
  });

  it("switching back to the board tab restores it and hides the form again", () => {
    cy.get('[data-cy="mobile-tab-chat"]').click();
    cy.get('[data-cy="details-panel"]').should("be.visible");

    cy.get('[data-cy="mobile-tab-board"]').click();
    cy.get('[data-cy="term-column"]').first().should("be.visible");
    cy.get('[data-cy="details-panel"]').should("not.be.visible");
  });

  it("the board tab still supports the full add-course flow at mobile width", () => {
    cy.get('[data-term="Fall 2026"] [data-cy="add-course"]').click();
    cy.get('[data-cy="course-search"]').type("CS 128");
    cy.get('[data-cy="course-result"]').first().click();
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').should("have.length", 1);
  });
});
