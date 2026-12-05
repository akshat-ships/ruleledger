import { expect, test, type Page } from "@playwright/test";

const MOCK = "http://127.0.0.1:4010";
const LINK = "L".repeat(43);
type Call = { method: string; path: string; auth: string | null; body: Record<string, unknown> | null };
const calls = async (page: Page): Promise<Call[]> => (await page.request.get(`${MOCK}/__calls`)).json();

test.describe.configure({ mode: "serial" });
test.beforeEach(async ({ request }) => { await request.get(`${MOCK}/__reset`); });

test("a client approves one change from the link, without an account", async ({ page }) => {
  await page.goto(`/approve#t=${LINK}`);
  const change = page.getByRole("article", { name: "Change to approve" });
  await expect(change).toContainText("Northwind invoices up to 3% over the PO are accepted.");
  await expect(change).toContainText("Dear Anita Rao");
  expect(page.url()).not.toContain(LINK);  // the token leaves the address bar and history
  await expect(page.getByRole("navigation", { name: "Main" })).toHaveCount(0);  // no app shell, no account
  await expect(change.getByRole("button", { name: "Approve" })).toBeDisabled();  // a reason is required
  await change.getByLabel(/Your reason/).fill("Agreed with our AP head on 4 Dec.");
  await change.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByRole("status")).toContainText("Your approval is recorded");
  const decision = (await calls(page)).find((c) => c.path === "/v1/approval-links/decision");
  expect(decision?.auth).toBeNull();  // never a user token
  expect(decision?.body).toEqual({ token: LINK, decision_digest: "e".repeat(64), approve: true, rationale: "Agreed with our AP head on 4 Dec." });
  expect((await calls(page)).every((c) => !c.path.includes(LINK))).toBe(true);  // the token is never in a URL
});

test("a used or wrong link says so and offers nothing to do", async ({ page }) => {
  await page.goto(`/approve#t=${"x".repeat(43)}`);
  await expect(page.getByText("This approval link is not valid any more")).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve" })).toHaveCount(0);
  await page.goto("/approve");
  await expect(page.getByText("This approval link is not valid any more")).toBeVisible();
});
