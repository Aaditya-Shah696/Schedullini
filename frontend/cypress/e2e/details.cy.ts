// Setting up a planner without the AI advisor: details form -> transcript ->
// save -> board and requirements follow. No LLM.

describe("details form (no LLM)", () => {
  beforeEach(() => {
    cy.resetPlan();
    cy.advisorKey(false);
    cy.visit("/planner");
  });

  it("adds a completed course, and it survives a reload", () => {
    cy.get('[data-cy="add-completed"]').click();
    cy.get('[data-cy="course-search"]').type("CS 128{enter}"); // Enter must not save the form
    cy.get('[data-cy="course-result"]').first().click();
    cy.get('[aria-label="When you took CS 128"]').select("Spring 2026");
    cy.get('[data-cy="save-details"]').click();
    cy.contains("Saved.").should("be.visible");
    cy.get('[data-term="Spring 2026"]').should("contain.text", "CS 128");

    cy.reload();
    cy.get('[aria-label="When you took CS 128"]').should("have.value", "Spring 2026");
  });

  it("reads a transcript, including a course the catalog doesn't have", () => {
    cy.get('[data-cy="details-transcript"]').selectFile("cypress/fixtures/transcript.pdf", { force: true });
    cy.contains("Found 3 courses").should("contain.text", "ZZ 999");
    cy.get('[aria-label="Remove ZZ 999"]').click();
    cy.get('[data-cy="save-details"]').click();
    cy.contains("Saved.").should("be.visible");
    cy.get('[data-term="Fall 2023"]').should("contain.text", "CS 225").and("not.contain.text", "ZZ 999");
  });
});

describe("my plan and the demo (no LLM)", () => {
  it("stay apart", () => {
    cy.resetPlan();
    cy.visit("/");
    cy.get('[data-cy="try-demo"]').click();
    cy.get('[data-cy="course-card"]', { timeout: 30000 }).should("have.length.greaterThan", 20);
    cy.visit("/");
    cy.contains("a", "Open my planner").click();
    cy.get('[data-term="Spring 2026"] [data-cy="course-card"]').should("have.length", 1);
    cy.get('[data-term="Fall 2026"] [data-cy="course-card"]').should("not.exist");
  });
});
