import { pick } from "./people";
import { expect, test, type Page } from "@playwright/test";

const MOCK = "http://127.0.0.1:4010";
async function calls(page: Page): Promise<{ method: string; path: string; body: Record<string, unknown> | null }[]> {
  return (await page.request.get(`${MOCK}/__calls`)).json();
}
// The latest write to this path (a list refresh with GET can follow it immediately).
const last = async (page: Page, suffix: string) => (await calls(page)).filter((c) => c.method !== "GET" && c.path.endsWith(suffix)).pop();

test.describe.configure({ mode: "serial" });
test.beforeEach(async ({ request }) => { await request.get(`${MOCK}/__reset`); });
test.afterAll(async ({ request }) => { await request.get(`${MOCK}/__reset`); });

test("documents show their progress, and owners read and re-sort messages", async ({ page }) => {
  await page.goto("/sources");
  await expect(page.getByText("Needs a person to check how it was read.")).toBeVisible();
  await page.getByRole("button", { name: "Messages" }).click();
  const messages = page.getByRole("list", { name: "Messages" });
  await expect(messages).toContainText("From Monday the Friday run moves to Thursday for December.");  // the text, not just a label
  await expect(messages).toContainText("Sorted by a fixed rule: Courtesy");
  await messages.getByRole("button", { name: "Sort differently" }).nth(1).click();
  await messages.getByLabel("Sort as").selectOption("practice");
  await messages.getByLabel(/Why/).fill("Shows how the team confirms receipt");
  await Promise.all([page.waitForResponse((r) => r.url().endsWith("/triage/relabel")), messages.getByRole("button", { name: "Save" }).click()]);
  await expect(messages).toContainText("Sorted by an owner: Shows how the team confirms receipt");
  expect((await last(page, "/triage/relabel"))?.body).toEqual({ source_id: "teams:ap-channel", revision_id: "r1",
    unit: "message:2@2026-11-20T09:05:00Z", label: "practice", rationale: "Shows how the team confirms receipt" });
});

test("upload, second-person check and release each need their own confirmation", async ({ page }) => {
  await page.goto("/sources");
  await page.getByRole("tab", { name: "Add and release" }).click();
  await page.locator('input[type="file"]').setInputFiles({ name: "Contoso terms.md", mimeType: "text/markdown", buffer: Buffer.from("# Terms\n\nNet 45 days.\n") });
  await expect(page.getByLabel(/Title/)).toHaveValue("Contoso terms.md");
  const submit = page.getByRole("button", { name: "Submit to quarantine" });
  await expect(submit).toBeDisabled();
  await page.getByLabel("I am allowed to submit this document to this workspace").check();
  await Promise.all([page.waitForResponse((r) => r.url().endsWith("/governance/uploads") && r.request().method() === "POST"), submit.click()]);
  const sent = await last(page, "/governance/uploads");
  expect(sent?.body).toMatchObject({ title: "Contoso terms.md", media_type: "text/markdown", content: "# Terms\n\nNet 45 days.\n", authorized: true });
  expect(String(sent?.body?.request_key)).toMatch(/^[0-9a-f]{32}$/);

  await page.locator('input[type="file"]').setInputFiles({ name: "scan.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4 synthetic") });
  await page.getByLabel("I am allowed to submit this document to this workspace").check();
  await Promise.all([page.waitForResponse((r) => r.url().endsWith("/uploads/stream") && r.status() === 202), submit.click()]);
  expect((await last(page, "/uploads/stream"))?.body).toMatchObject({ media_type: "application/pdf", title: "scan.pdf",
    bytes: "%PDF-1.4 synthetic", size_bytes: 18, intact: true, authorized: true });  // the file's own bytes, not base64

  await page.locator('input[type="file"]').setInputFiles({ name: "big.txt", mimeType: "text/plain", buffer: Buffer.alloc(70_000, "a") });
  await expect(page.getByText("The file is larger than 64 KB.")).toBeVisible();

  const uploads = page.getByRole("list", { name: "Your uploads" });
  const contract = uploads.getByRole("listitem").filter({ hasText: "Northwind contract.pdf" });
  await pick(contract, "Who should check it?", "priya");
  await expect(contract.getByRole("button", { name: "Ask them to check it" })).toBeDisabled();
  await contract.getByLabel("I allow this person to open this document").check();
  await Promise.all([page.waitForResponse((r) => r.url().endsWith("/up-1/assignment")), contract.getByRole("button", { name: "Ask them to check it" }).click()]);
  expect((await last(page, "/up-1/assignment"))?.body).toEqual({ reviewer_id: "priya", authorized: true });
  await expect(contract).toContainText("With the reviewer");

  const sop = uploads.getByRole("listitem").filter({ hasText: "AP SOP v4.1.docx" });
  await expect(sop.getByRole("button", { name: "Send for processing" })).toBeDisabled();
  await sop.getByLabel("I allow Ruleledger to process this document").check();
  await Promise.all([page.waitForResponse((r) => r.url().endsWith("/up-2/release")), sop.getByRole("button", { name: "Send for processing" }).click()]);
  expect((await last(page, "/up-2/release"))?.body).toEqual({ receipt_id: "rc-2", authorized: true, reviewer_access: false });
  await expect(sop).toContainText("Sent for processing");
  await expect(uploads.getByRole("listitem").filter({ hasText: "Vendor list.xlsx" })).toContainText("Being screened");
});

test("documents still stating an old rule show the suggested wording", async ({ page }) => {
  await page.goto("/sources");
  await page.getByRole("tab", { name: "Documents to update" }).click();
  await expect(page.locator("del")).toHaveText("1%");
  await expect(page.locator("ins")).toHaveText("2%");
  await page.getByLabel(/Note/).fill("FAQ updated on the intranet.");
  await Promise.all([page.waitForResponse((r) => r.url().endsWith("/edit-drafts/decision")), page.getByRole("button", { name: "I updated the document" }).click()]);
  expect((await last(page, "/edit-drafts/decision"))?.body).toEqual({ change_id: "pub-2", source_id: "manual:faq", revision_id: "r1", locator: "line:4",
    applied: true, rationale: "FAQ updated on the intranet." });
  await expect(page.getByText("No documents need updating")).toBeVisible();
});

test("an owner decides who can read an uploaded document; connected sources show their own access", async ({ page }) => {
  await page.request.get("http://127.0.0.1:4010/__reset");
  await page.goto("/sources");
  const sop = page.getByLabel("Document AP SOP v4 (scanned)");
  await expect(sop).toContainText("Readable by: owners only (not decided yet). Processors get no answers from it until you decide.");
  await expect(page.getByLabel("Document AP floor")).toContainText("members of the connected channel");
  await sop.getByRole("button", { name: "Change" }).click();
  const form = sop.getByRole("group", { name: "Who can read it" });
  await form.getByLabel("Who can read it").selectOption("workspace");
  await expect(form.getByRole("button", { name: "Save" })).toBeDisabled();
  await form.getByLabel("Why").fill("AP SOP for all processors");
  await form.getByRole("button", { name: "Save" }).click();
  await expect(sop).toContainText("Readable by: everyone in the workspace");
  const sent = (await (await page.request.get("http://127.0.0.1:4010/__calls")).json()).filter((c: { path: string; method: string }) => c.path.endsWith("/audience")).pop();
  expect(sent.body).toEqual({ audience: "workspace", reason: "AP SOP for all processors" });
});
