import { defineConfig, devices } from "@playwright/test";

const executablePath = process.env.CHROME_PATH; // a local Chrome when Playwright's own browser is not installed

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  retries: process.env.CI ? 1 : 0,
  use: { baseURL: "http://127.0.0.1:3100", trace: "retain-on-failure", ...(executablePath ? { launchOptions: { executablePath } } : {}) },
  workers: 1, // the mock API keeps review state shared by all tests
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } },
    { name: "mobile", use: { ...devices["Desktop Chrome"], viewport: { width: 390, height: 844 } } },
  ],
  webServer: [
    { command: "node e2e/mock-api.mjs", url: "http://127.0.0.1:4010/__calls", reuseExistingServer: false, env: { MOCK_PORT: "4010" } },
    {
      command: "npx next dev -p 3100 -H 127.0.0.1",
      url: "http://127.0.0.1:3100/api/auth/providers",
      timeout: 180_000,
      reuseExistingServer: false,
      env: {
        RULELEDGER_API_URL: "http://127.0.0.1:4010",
        RULELEDGER_WORKSPACE_ID: "ap",
        NEXT_PUBLIC_WORKSPACE_ID: "ap",
        RULELEDGER_DEV_TOKEN: "e2e-dev-token",
        NEXTAUTH_SECRET: "e2e-only-secret-not-used-elsewhere",
        NEXTAUTH_URL: "http://127.0.0.1:3100",
        NEXT_TELEMETRY_DISABLED: "1",
      },
    },
  ],
});
