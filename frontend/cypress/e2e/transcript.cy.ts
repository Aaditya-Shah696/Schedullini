// Transcript drop -> upload -> agent-driven confirm -> written record.
//
// Gated like chat-loop.cy.ts (CYPRESS_LIVE_LLM=1). The fixture PDF is plain
// text that transcripts/parser.py's regex pass alone can structure — only
// the agent's own confirm turn needs the live LLM, not PDF parsing itself.

const live = Boolean(Cypress.env("LIVE_LLM"));

(live ? describe : describe.skip)("transcript upload (live agent)", () => {
  beforeEach(() => {
    cy.resetPlan();
    cy.visit("/planner");
    cy.get('[data-cy="term-column"]').should("have.length.greaterThan", 3);
  });

  it("drag-and-drop upload flows through the confirm card to a written record", () => {
    cy.get('[data-cy="chat-pane"]').selectFile("cypress/fixtures/transcript.pdf", { action: "drag-drop" });

    cy.get('[data-cy="assistant-message"], [data-cy="tool-chip"]', { timeout: 60000 }).should("exist");

    // Confirm card renders the actual staged course list, not just prose —
    // including the deliberately-unknown ZZ 999 highlighted.
    cy.get('[data-cy="confirm-card"]', { timeout: 60000 }).should("exist");
    cy.get('[data-cy="staged-diff-courses"]')
      .should("contain.text", "CS 225")
      .and("contain.text", "MATH 231")
      .and("contain.text", "ZZ 999");

    // Capture the transcript id the UI auto-sent ("I uploaded my transcript
    // (id <uuid>)...") to verify the write server-side after confirming.
    cy.get('[data-cy="chat-pane"]')
      .invoke("text")
      .then((text) => {
        const match = text.match(/\(id ([0-9a-f-]{36})\)/);
        if (!match) throw new Error("the auto-sent message should name the transcript id");
        const transcriptId = match[1];

        cy.get('[data-cy="confirm-accept"]').first().click();
        cy.get('[data-cy="confirm-card"]', { timeout: 60000 }).should("contain.text", "accepted");

        cy.request({
          url: `${Cypress.env("API_URL")}/api/transcripts/${transcriptId}`,
          headers: { "X-Dev-User-Id": Cypress.env("DEV_USER_ID") },
        })
          .its("body.status")
          .should("eq", "confirmed");
      });
  });

  it("the picker (paperclip button) uploads the same way as the drop zone", () => {
    cy.get('[data-cy="transcript-file-input"]').selectFile("cypress/fixtures/transcript.pdf", { force: true });

    cy.get('[data-cy="confirm-card"]', { timeout: 60000 }).should("exist");
    cy.get('[data-cy="staged-diff-courses"]').should("contain.text", "CS 225");
  });

  it("rejecting the confirm card writes nothing", () => {
    cy.get('[data-cy="chat-pane"]').selectFile("cypress/fixtures/transcript.pdf", { action: "drag-drop" });
    cy.get('[data-cy="confirm-card"]', { timeout: 60000 }).should("exist");

    cy.get('[data-cy="chat-pane"]')
      .invoke("text")
      .then((text) => {
        const match = text.match(/\(id ([0-9a-f-]{36})\)/);
        if (!match) throw new Error("the auto-sent message should name the transcript id");
        const transcriptId = match[1];

        cy.get('[data-cy="confirm-reject"]').first().click();
        cy.get('[data-cy="confirm-card"]', { timeout: 60000 }).should("contain.text", "rejected");

        cy.request({
          url: `${Cypress.env("API_URL")}/api/transcripts/${transcriptId}`,
          headers: { "X-Dev-User-Id": Cypress.env("DEV_USER_ID") },
        })
          .its("body.status")
          .should("not.eq", "confirmed");
      });
  });
});
