// Global vitest setup: jest-dom matchers + RTL cleanup between tests.
// `globals` isn't enabled — every test file imports from "vitest" explicitly.
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";
import "@testing-library/jest-dom/vitest";

afterEach(() => {
  cleanup();
});
