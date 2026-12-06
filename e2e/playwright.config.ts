import { defineConfig } from "@playwright/test";

// Run via scripts/e2e.sh, which starts a disposable compose project and sets E2E_*.
export default defineConfig({
  testDir: "tests",
  timeout: 90_000,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: process.env.E2E_BASE_URL,
    channel: "chrome", // the locally installed Google Chrome
    headless: true,
  },
});
