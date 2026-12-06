import { expect, test } from "@playwright/test";

const MOCK = "http://127.0.0.1:4010";
test.beforeEach(async ({ request }) => { await request.get(`${MOCK}/__reset`); });

test("owners see the questions people asked in their sources, and can filter them", async ({ page }) => {
  await page.goto("/insights");
  await page.getByRole("tab", { name: "Questions people asked" }).click();
  const list = page.getByRole("list", { name: "Questions asked" });
  await expect(list.getByRole("listitem")).toHaveCount(2);
  await expect(list).toContainText("AP floor (Teams)");
  await page.getByLabel("Filter").fill("kestrel");
  await expect(list.getByRole("listitem")).toHaveCount(1);
  await expect(list).toContainText("Who approves Kestrel invoices over 5 lakh?");
});

test("people see what was sent to them, including answers a change affects", async ({ page }) => {
  await page.goto("/changes");
  await page.getByRole("tab", { name: "Sent to you" }).click();
  const list = page.getByRole("list", { name: "Your notifications" });
  const recall = list.getByRole("listitem").filter({ hasText: "Affects an answer you got" });
  await expect(recall).toContainText("You asked “What is the price tolerance for Northwind?”");
  await expect(list.getByRole("listitem").filter({ hasText: "Payments" })).toContainText("shown here only");
});

test("owners view and download the audit log for a period, safe to open in a spreadsheet", async ({ page }) => {
  await page.goto("/setup");
  await page.getByRole("tab", { name: "Audit log" }).click();
  await page.getByRole("button", { name: "Show" }).click();
  const table = page.getByRole("table", { name: "Audit log" });
  await expect(table).toContainText("set topic risk");
  await expect(table).toContainText("Published");
  const [file] = await Promise.all([page.waitForEvent("download"), page.getByRole("button", { name: "Download CSV" }).click()]);
  expect(file.suggestedFilename()).toMatch(/^ruleledger-audit-.*\.csv$/);
  const text = (await (await file.createReadStream()).toArray()).join("");
  expect(text.split("\r\n")[0]).toBe("recorded_at,stream,action,actor,subject_type,subject_id,details");
  expect(text).toContain(',"\'=SUM(1)",');  // a cell starting with = is quoted and defused for spreadsheets
});

test("owners see the approval reminders and escalations that went out", async ({ page }) => {
  await page.goto("/review");
  await page.getByRole("tab", { name: "Deadlines" }).click();
  const sent = page.getByRole("list", { name: "Approval alerts sent" });
  await expect(sent.getByRole("listitem")).toHaveCount(2);
  await expect(sent.getByRole("listitem").first()).toContainText("Escalated");
  await expect(sent.getByRole("listitem").first()).toContainText("to meena");
});
