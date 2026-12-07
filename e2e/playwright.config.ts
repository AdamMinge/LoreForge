import { defineConfig } from "@playwright/test";

// Run via scripts/e2e.sh, which starts a disposable compose project and sets E2E_*.
// In --https mode Chrome gets a HOME whose NSS database trusts the stack's CA root (the
// player's one-time step) and resolves the test host name locally.
const chromeHome = process.env.E2E_CHROME_HOME;
const hostRules = process.env.E2E_HOST_RULES;

export default defineConfig({
  testDir: "tests",
  timeout: 90_000,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: process.env.E2E_BASE_URL,
    channel: "chrome", // the locally installed Google Chrome
    headless: true,
    ignoreHTTPSErrors: false,
    launchOptions: {
      args: hostRules ? [`--host-resolver-rules=${hostRules}`] : [],
      env: chromeHome ? { ...process.env, HOME: chromeHome } : undefined,
    },
  },
});
