import { defineConfig, devices } from "@playwright/test";

import { randomBytes } from "node:crypto";

import { hashPassword } from "./lib/auth.ts";

const executablePath = process.env.CHROME_PATH; // a local Chrome when Playwright's own browser is not installed
// A throwaway operator and session key, made fresh for each run (the test workers inherit them through the
// environment); the real ones come from Vercel settings.
process.env.SITE_E2E_OPERATOR_KEY ??= randomBytes(24).toString("base64url");
process.env.SITE_E2E_SESSION_KEY ??= randomBytes(32).toString("base64url");
export const OPERATOR = { email: "operator@rule.example", password: process.env.SITE_E2E_OPERATOR_KEY };
const DATABASE_URL = process.env.SITE_TEST_DATABASE_URL ?? "postgresql://ruleledger_test:x@127.0.0.1:55432/site_test";

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  retries: process.env.CI ? 1 : 0,
  use: { baseURL: "http://127.0.0.1:3200", trace: "retain-on-failure", ...(executablePath ? { launchOptions: { executablePath } } : {}) },
  workers: 1, // tests share one database
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } },
    { name: "mobile", use: { ...devices["Desktop Chrome"], viewport: { width: 390, height: 844 } } },
  ],
  webServer: {
    command: "node scripts/migrate.mjs && npx next dev -p 3200 -H 127.0.0.1",
    url: "http://127.0.0.1:3200/privacy",
    timeout: 180_000,
    reuseExistingServer: false,
    env: {
      DATABASE_URL,
      SESSION_SECRET: process.env.SITE_E2E_SESSION_KEY,
      CONSOLE_OPERATORS: `${OPERATOR.email}=${hashPassword(OPERATOR.password)}`,
      NEXT_PUBLIC_CONTACT_EMAIL: "hello@rule.example",
      NEXT_TELEMETRY_DISABLED: "1",
      NEW_REQUEST_WEBHOOK_URL: "http://127.0.0.1:3299/hook",  // site.spec.ts listens here in one test; elsewhere nothing does
    },
  },
});
