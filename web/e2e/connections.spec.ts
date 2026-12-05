import { expect, test, type Page } from "@playwright/test";

const MOCK = "http://127.0.0.1:4010";
type Call = { method: string; path: string; body: Record<string, unknown> | null };
const calls = async (page: Page): Promise<Call[]> => (await page.request.get(`${MOCK}/__calls`)).json();

test.beforeEach(async ({ request }) => { await request.get(`${MOCK}/__reset`); });

test("an owner connects a Slack channel by pasting its address and sees live connections' health", async ({ page }) => {
  await page.goto("/sources");
  await page.getByRole("tab", { name: "Connections" }).click();
  const list = page.getByRole("list", { name: "Connections" });
  await expect(list).toContainText("AP floor");
  await expect(list).toContainText("Live, with problems");
  await expect(list).toContainText("42 threads or items");
  await expect(list.getByRole("alert")).toContainText("3 failed attempts (the provider asked us to slow down)");
  const form = page.getByLabel("Connect a source");
  await form.getByLabel("What to connect").selectOption("slack-channel");
  await expect(form).toContainText("app.slack.com/client");
  await form.getByLabel("Name it").fill("Northwind AP channel");
  await form.getByLabel("Link").fill("https://acme.slack.com/archives/C0X");
  await form.getByRole("button", { name: "Request this connection" }).click();
  await expect(form.getByText("Check the link or identifier")).toBeVisible();
  await form.getByLabel("Link").fill("https://app.slack.com/client/T0RULES1/C0APFLOOR");
  await form.getByRole("button", { name: "Request this connection" }).click();
  await expect(list).toContainText("Northwind AP channel");
  await expect(list).toContainText("Waiting for an administrator");
  const sent = (await calls(page)).filter((c) => c.path.endsWith("/governance/connections") && c.method === "POST").pop();
  expect(sent?.body).toEqual({ provider: "slack-channel", label: "Northwind AP channel", authorized: true, link: "https://app.slack.com/client/T0RULES1/C0APFLOOR" });
});

test("an administrator approves only after the three checks", async ({ page }) => {
  await page.goto("/sources");
  await page.getByRole("tab", { name: "Connections" }).click();
  const queue = page.getByLabel("Waiting for your approval");
  await expect(queue).toContainText("Kestrel channel");
  const approve = queue.getByRole("button", { name: "Approve", exact: true });
  await expect(approve).toBeDisabled();
  for (const box of await queue.getByRole("checkbox").all()) await box.check();
  await approve.click();
  await expect(queue).toHaveCount(0);
  const decided = (await calls(page)).find((c) => c.path.endsWith("/microsoft-admin-reviews/req-9"));
  expect(decided?.body).toEqual({ approved: true, consent_verified: true, collection_verified: true, identity_mapping_verified: true });
});
