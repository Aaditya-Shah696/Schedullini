import { defineConfig } from "cypress";

// E2E expects both dev servers running:
//   backend:  DEV_AUTH_BYPASS=1 python manage.py runserver 8000
//   frontend: npm run dev   (with VITE_DEV_USER_ID set, e.g. in .env.local)
//
// Overridable via env vars:
//   CYPRESS_BASE_URL   frontend origin (default http://localhost:5173)
//   CYPRESS_API_URL    backend origin, used by cy.resetPlan() etc (default http://127.0.0.1:8000)
//
// Chat spec also requires CYPRESS_LIVE_LLM=1 plus a real provider key on the
// backend; without CYPRESS_LIVE_LLM it is deselected.
export default defineConfig({
  e2e: {
    baseUrl: process.env.CYPRESS_BASE_URL || "http://localhost:5173",
    supportFile: "cypress/support/e2e.ts",
    specPattern: "cypress/e2e/**/*.cy.ts",
    video: false,
    defaultCommandTimeout: 8000,
    setupNodeEvents(on) {
      // a11y.cy.ts: prints violation details (cypress-axe only reports a count).
      on("task", {
        table(rows: unknown[]) {
          console.table(rows);
          return null;
        },
      });
    },
  },
  env: {
    DEV_USER_ID: "11111111-1111-4111-8111-111111111111",
    API_URL: process.env.CYPRESS_API_URL || "http://127.0.0.1:8000",
  },
});
