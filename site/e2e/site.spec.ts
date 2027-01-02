import { createServer } from "node:http";

import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import postgres from "postgres";

import { OPERATOR } from "../playwright.config";

const sql = postgres(process.env.SITE_TEST_DATABASE_URL ?? "postgresql://ruleledger_test:x@127.0.0.1:55432/site_test", { max: 1, onnotice: () => {} });

test.beforeEach(async () => {
  await sql`TRUNCATE access_requests, onboarding, console_sign_in_failures, console_audit CASCADE`;
});
test.afterAll(async () => { await sql.end(); });
const closers: (() => Promise<void>)[] = [];
test.afterEach(async () => { while (closers.length) await closers.pop()!(); });

async function accessible(page: Page) {
  const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(", ")}`)).toEqual([]);
}

async function fill(page: Page, overrides: Record<string, string> = {}) {
  const v = { name: "Asha Mehta", email: "asha@northwind.example", company: "Northwind Traders", role: "AP lead", ...overrides };
  await page.getByLabel("Your name").fill(v.name);
  await page.getByLabel("Work email").fill(v.email);
  await page.getByLabel("Company", { exact: true }).fill(v.company);
  await page.getByLabel("Your role").fill(v.role);
  await page.getByLabel("Company size").selectOption("250 to 1,000");
  await page.getByLabel("Team that would use it first").selectOption("Finance and accounts");
  await page.getByLabel("Email and documents are in").selectOption("Microsoft 365");
  await page.getByLabel(/Where do your rules live/).fill("SOPs in SharePoint; changes arrive by client email.");
}

test("homepage: the answer changes with the date, and the page is accessible", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Know which rule applies. Today, or on any date.");
  const demo = page.getByRole("figure", { name: "Example: the same question answered for two dates" });
  await expect(demo).toContainText("3%");
  await expect(demo).toContainText("In force since 1 December 2026");
  await demo.getByText("On 15 November").click();
  await expect(demo).toContainText("5%");
  await expect(demo).toContainText("Accounts payable SOP, version 7, section 4.2");
  await expect(page.getByRole("list").filter({ hasText: "The owner decides" }).getByRole("listitem")).toHaveCount(4);
  await accessible(page);
  await page.getByRole("link", { name: "Request access" }).first().click();
  await expect(page).toHaveURL(/\/request-access$/);
});

test("request access: says what's wrong, saves once, and a repeat looks the same", async ({ page }) => {
  // The operators' webhook (playwright.config sets NEW_REQUEST_WEBHOOK_URL to this address).
  const pings: { text: string }[] = [];
  const hook = createServer((req, res) => {
    let body = "";
    req.on("data", (c) => { body += c; });
    req.on("end", () => { pings.push(JSON.parse(body)); res.end("ok"); });
  });
  await new Promise<void>((done) => hook.listen(3299, "127.0.0.1", done));
  closers.push(() => new Promise<void>((done) => (hook.listening ? hook.close(() => done()) : done())));
  await page.goto("/request-access");
  await accessible(page);
  await page.getByRole("button", { name: "Send request" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "answers need fixing" })).toBeVisible();
  await expect(page.getByLabel("Your name")).toBeFocused();
  await fill(page, { email: "asha@" });
  await page.getByRole("button", { name: "Send request" }).click();
  await expect(page.getByText("Enter a work email address, like name@company.com.")).toBeVisible();
  await expect(page.getByText("Confirm you've read how we use these details.")).toBeVisible();
  await page.getByLabel("Work email").fill("Asha@Northwind.example");
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Send request" }).click();
  await expect(page.getByRole("status")).toContainText("Thanks, we have your request");
  const rows = await sql`SELECT id,work_email,company,personal_email,privacy_version,status,address_tag FROM access_requests`;
  expect(rows.length).toBe(1);
  expect(rows[0]).toMatchObject({ work_email: "asha@northwind.example", company: "Northwind Traders", personal_email: false, status: "new" });
  expect(rows[0].address_tag).toMatch(/^[0-9a-f]{32}$/);
  // The same person again the same day: the same thanks, nothing new saved.
  await page.goto("/request-access");
  await fill(page);
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Send request" }).click();
  await expect(page.getByRole("status")).toContainText("Thanks, we have your request");
  expect((await sql`SELECT count(*)::int AS n FROM access_requests`)[0].n).toBe(1);
  await expect.poll(() => pings.length).toBeGreaterThan(0);  // sent after the reply
  // One ping for the new request, none for the repeat; the company and a console link, never the person.
  expect(pings).toEqual([{ text: `New access request: Northwind Traders (250 to 1,000 people, Microsoft 365). Open the console: https://nekora.app/console/requests/${rows[0].id}` }]);
  expect(JSON.stringify(pings)).not.toMatch(/asha/i);
});

test("the form API refuses other sites, bots and junk", async ({ page, request }) => {
  const valid = { name: "Bot", work_email: "bot@spam.example", company: "Spam Co", role_title: "Bot", company_size: "Under 50", team: "Other",
    suite: "Neither", message: "", privacy: true };
  expect((await request.post("/api/requests", { data: valid, headers: { origin: "https://evil.example" } })).status()).toBe(403);
  expect((await request.post("/api/requests", { data: { ...valid, website: "http://spam" }, headers: { origin: "http://127.0.0.1:3200" } })).status()).toBe(200);
  expect((await request.post("/api/requests", { data: { ...valid, company_size: "huge" }, headers: { origin: "http://127.0.0.1:3200" } })).status()).toBe(422);
  expect((await sql`SELECT count(*)::int AS n FROM access_requests`)[0].n).toBe(0);  // the honeypot was not saved
  await page.goto("/privacy");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("How we use the details you send");
  await expect(page.getByText("we delete your request 180 days after that decision")).toBeVisible();
  await accessible(page);
});

async function signIn(page: Page, password = OPERATOR.password) {
  await page.goto("/console");
  await page.getByLabel("Email").fill(OPERATOR.email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
}

test("console: only operators get in; wrong passwords are counted", async ({ page, request }) => {
  await page.goto("/console/requests");
  await expect(page).toHaveURL(/\/console$/);
  await signIn(page, "wrong password here");
  await expect(page.getByRole("alert").filter({ hasText: "don't match an operator" })).toBeVisible();
  expect((await sql`SELECT count(*)::int AS n FROM console_sign_in_failures`)[0].n).toBe(1);
  expect((await request.post("/console/api/requests/00000000-0000-0000-0000-000000000000/decision",
    { data: { approve: true }, headers: { origin: "http://127.0.0.1:3200" } })).status()).toBe(401);
  await signIn(page);
  await expect(page.getByRole("heading", { name: "Access requests" })).toBeVisible();
  await expect(page.getByText("No requests yet.")).toBeVisible();
  const cookie = (await page.context().cookies()).find((c) => c.name === "rl_console")!;
  expect([cookie.httpOnly, cookie.sameSite, cookie.path]).toEqual([true, "Strict", "/console"]);
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
});

test("console: approve, fill tenant details, get the block, work through the steps; declining needs a reason", async ({ page }) => {
  const [{ id }] = await sql`INSERT INTO access_requests (name,work_email,company,role_title,company_size,team,suite,message,personal_email,privacy_version,address_tag)
    VALUES ('Asha Mehta','asha@northwind.example','Northwind Traders','AP lead','250 to 1,000','Finance and accounts','Microsoft 365','',false,'2026-12-18','t') RETURNING id`;
  await sql`INSERT INTO access_requests (name,work_email,company,role_title,company_size,team,suite,message,personal_email,privacy_version,address_tag)
    VALUES ('Ravi K','ravi@gmail.com','Kestrel','Clerk','Under 50','Other','Neither','',true,'2026-12-18','t')`;
  await signIn(page);
  await expect(page.getByText("2 waiting for a decision.")).toBeVisible();
  await accessible(page);

  await page.getByRole("link", { name: /Kestrel/ }).click();
  await expect(page.getByText("Sent from a personal mailbox")).toBeVisible();
  await expect(page.getByText("without Microsoft 365 they can't sign in yet")).toBeVisible();
  await page.getByRole("button", { name: "Decline" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "Say why, for the record." })).toBeVisible();
  await page.getByLabel("Note for the record").fill("Google-only; can't sign in yet");
  await page.getByRole("button", { name: "Decline" }).click();
  await expect(page.getByRole("heading", { name: "Declined" })).toBeVisible();

  await page.goto(`/console/requests/${id}`);
  await page.getByRole("button", { name: "Approve and start onboarding" }).click();
  await expect(page.getByRole("heading", { name: "Onboarding" })).toBeVisible();
  await expect(page.getByText("0 of 8 steps done.")).toBeVisible();
  await expect(page.getByLabel("Organisation name")).toHaveValue("Northwind Traders");
  await expect(page.getByRole("button", { name: "Mark done: Tenant details complete" })).toBeDisabled();
  await page.getByRole("button", { name: "Mark done: Fit call held" }).click();
  await expect(page.getByText("1 of 8 steps done.")).toBeVisible();

  await page.getByLabel("Microsoft Entra tenant ID").fill("not a guid");
  await page.getByRole("button", { name: "Save tenant details" }).click();
  await expect(page.getByText("A GUID, like")).toBeVisible();
  await expect(page.getByLabel("Tenant block", { exact: true })).toHaveCount(0);
  await page.getByLabel("First workspace ID").fill("ap");
  await page.getByLabel("First workspace name").fill("Accounts payable");
  await page.getByLabel("Microsoft Entra tenant ID").fill("0F8FAD5B-D9CB-469F-A165-70867728950E");
  await page.getByLabel("First owner's Entra object ID").fill("7c9e6679-7425-40de-944b-e07fc1f90ae7");
  await page.getByLabel("Monthly model budget (USD)").fill("25");
  await page.getByLabel("AI calls per minute").fill("30");
  await expect(page.getByLabel("Extraction model")).toHaveValue("claude-sonnet-5-5");
  await page.getByRole("button", { name: "Save tenant details" }).click();
  const block = page.getByLabel("Tenant block", { exact: true });
  await expect(block).toBeVisible();
  expect(JSON.parse((await block.textContent())!)).toEqual({ organization_name: "Northwind Traders", workspace_id: "ap", workspace_name: "Accounts payable",
    entra_tenant_id: "0f8fad5b-d9cb-469f-a165-70867728950e", owner_object_id: "7c9e6679-7425-40de-944b-e07fc1f90ae7", monthly_budget_usd: 25,
    calls_per_minute: 30, extraction_model_id: "claude-sonnet-5-5" });
  await page.getByRole("button", { name: "Mark done: Tenant details complete" }).click();
  await expect(page.getByText("2 of 8 steps done.")).toBeVisible();
  await page.getByRole("button", { name: "Reopen: Fit call held" }).click();
  await expect(page.getByText("1 of 8 steps done.")).toBeVisible();
  await expect(page.getByRole("region", { name: "History" })).toContainText("Step reopened by operator@rule.example (Fit call held)");
  const actions = (await sql`SELECT action FROM console_audit WHERE request_id=${id} ORDER BY id`).map((r) => r.action);
  expect(actions).toEqual(["approved", "step_done", "tenant_saved", "step_done", "step_undone"]);
  await accessible(page);
});
