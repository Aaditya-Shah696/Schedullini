// Smoke test: with neither VITE_DEV_USER_ID nor VITE_SUPABASE_* set, the app
// must route to /login and explain itself, not hang on a blank screen.
//
// Requires its own frontend dev server with all three env vars cleared — not
// part of the default run. Skipped unless explicitly opted into:
//
//   VITE_DEV_USER_ID= VITE_SUPABASE_URL= VITE_SUPABASE_ANON_KEY= \
//     npx vite --port 5174
//   CYPRESS_AUTH_UNCONFIGURED=1 CYPRESS_BASE_URL=http://127.0.0.1:5174 \
//     npx cypress run --spec cypress/e2e/auth-not-configured.cy.ts

const run = Boolean(Cypress.env("AUTH_UNCONFIGURED"));

(run ? describe : describe.skip)("auth not configured (smoke)", () => {
  it("visiting /planner directly redirects to /login and explains why, instead of a blank screen", () => {
    cy.visit("/planner");
    cy.location("pathname", { timeout: 10000 }).should("eq", "/login");
    cy.contains("Sign-in isn't configured").should("be.visible");
    cy.contains("VITE_DEV_USER_ID").should("exist");
  });

  it("the landing page's 'Open my planner' link also ends on /login, not a blank screen", () => {
    cy.visit("/");
    cy.contains("a", "Open my planner").click();
    cy.location("pathname", { timeout: 10000 }).should("eq", "/login");
  });
});
