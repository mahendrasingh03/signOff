import { defineConfig } from "@playwright/test";

// Expects the whole stack to be running: `docker compose up` serves it on port 3000.
export default defineConfig({
  testDir: "./e2e",
  timeout: 120_000,
  expect: { timeout: 60_000 }, // runs include real background work
  use: { baseURL: process.env.BASE_URL ?? "http://localhost:3000", screenshot: "only-on-failure", trace: "retain-on-failure" },
});
