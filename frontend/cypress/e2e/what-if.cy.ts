// The what-if page replans on the server and leaves the board alone. No LLM.

describe("what if (no LLM)", () => {
  it("replans the demo student's courses without changing the board", () => {
    cy.visit("/");
    cy.get('[data-cy="try-demo"]').click();
    cy.get('[data-cy="course-card"]', { timeout: 30000 }).should("have.length.greaterThan", 20);
    cy.get('[data-cy="plan-version"]').invoke("text").as("version");
    cy.get('[data-cy="what-if"]').click();

    cy.contains('[data-cy="what-if-answer"]', "Now: your last term is");
    cy.get('[data-cy="what-if-away"] option').eq(1).invoke("val").then((term) => {
      cy.get('[data-cy="what-if-away"]').select(String(term));
      cy.contains('[data-cy="what-if-answer"]', "1 term later");
      cy.get('[data-cy="what-if-terms"] summary').click();
      cy.get('[data-cy="what-if-terms"]').should("not.contain.text", String(term));
    });

    cy.contains("a", "My planner").click();
    cy.get('[data-cy="course-card"]').should("have.length.greaterThan", 20);
    cy.get("@version").then((version) => {
      cy.get('[data-cy="plan-version"]').should("have.text", String(version));
    });
  });
});
