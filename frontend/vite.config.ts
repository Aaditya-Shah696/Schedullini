/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ mode }) => {
  // API proxy target, overridable via VITE_API_TARGET (default 8000).
  const env = loadEnv(mode, import.meta.dirname, "");
  const apiTarget = env.VITE_API_TARGET || "http://127.0.0.1:8000";
  return {
    plugins: [react()],
    server: {
      // IPv4 explicit: a bare "localhost" bind can land on ::1 only, which
      // Cypress (dialing 127.0.0.1) can't reach.
      host: "127.0.0.1",
      port: 5173,
      proxy: {
        "/api": {
          target: apiTarget,
          changeOrigin: true,
        },
      },
    },
    test: {
      environment: "jsdom",
      include: ["src/**/*.test.{ts,tsx}"],
      setupFiles: ["./src/test-setup.ts"],
    },
  };
});
