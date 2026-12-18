import { pick } from "./people";
import { expect, test, type Page } from "@playwright/test";

const MOCK = "http://127.0.0.1:4010";
async function calls(page: Page): Promise<{ method: string; path: string; body: Record<string, unknown> | null }[]> {
  return (await page.request.get(`${MOCK}/__calls`)).json();
}
// The latest write to this path (the screen reloads the same path with GET right after).
const last = async (page: Page, suffix: string) => (await calls(page)).filter((c) => c.method !== "GET" && c.path.endsWith(suffix)).pop();
const saved = (page: Page, suffix: string) => page.waitForResponse((r) => r.url().endsWith(suffix) && r.request().method() !== "GET");

test.describe.configure({ mode: "serial" });
test.beforeEach(async ({ request }) => { await request.get(`${MOCK}/__reset`); });
test.afterAll(async ({ request }) => { await request.get(`${MOCK}/__reset`); });  // later files expect the owner

test("topic risk and scoped owners", async ({ page }) => {
  await page.goto("/setup");
  const price = page.getByRole("listitem").filter({ has: page.getByText("Price tolerance", { exact: true }) });
  await expect(price.getByRole("list", { name: "Owners of Price tolerance" })).toContainText("Priya Raman · client: Northwind");
  await price.getByRole("button", { name: "Change" }).click();
  await price.getByLabel("Risk").selectOption("high");
  await price.getByLabel(/Why/).fill("Client money");
  await Promise.all([saved(page, "/topics/risk"), price.getByRole("button", { name: "Save risk" }).click()]);
  expect((await last(page, "/topics/risk"))?.body).toEqual({ topic: "Price tolerance", risk: "high", rationale: "Client money" });
  await expect(price).toContainText("High risk");
  await price.getByLabel("Add an owner").selectOption("ravi");
  await expect(price.getByLabel("Add an owner").locator("option", { hasText: "clerk" })).toHaveCount(0);  // employees can't own topics
  await price.getByLabel("For").selectOption("general");
  await Promise.all([saved(page, "/topic-owners"), price.getByRole("button", { name: "Add owner" }).click()]);
  expect((await last(page, "/topic-owners"))?.body).toEqual({ topic: "Price tolerance", principal_id: "ravi", applicability: {} });
  await expect(price).toContainText("ravi · general rule only");
  await Promise.all([saved(page, "/topic-owners"), price.getByRole("button", { name: "Remove Priya Raman as owner (client: Northwind)" }).click()]);
  expect((await last(page, "/topic-owners"))?.body).toEqual({ topic: "Price tolerance", principal_id: "priya", applicability: { client: "Northwind" }, active: false });
});

test("review deadlines and contact emails", async ({ page }) => {
  await page.goto("/setup");
  await page.getByRole("tab", { name: "Review deadlines" }).click();
  await expect(page.getByLabel(/High-risk/)).toHaveValue("2");
  await page.getByLabel(/High-risk/).fill("0");
  await expect(page.getByRole("button", { name: "Save" })).toBeDisabled();
  await page.getByLabel(/High-risk/).fill("1");
  await Promise.all([saved(page, "/review-targets"), page.getByRole("button", { name: "Save" }).click()]);
  expect((await last(page, "/review-targets"))?.body).toEqual({ high_risk_days: 1, normal_days: 5 });

  await page.getByRole("tab", { name: "People" }).click();
  const priya = page.getByRole("row").filter({ hasText: "Priya Raman" });
  await expect(priya).toContainText("p***@contoso.example");
  await expect(priya).toContainText("priya");  // the ID under the name, for admins matching records
  await expect(page.getByText("3 of 4 have no email on file", { exact: false })).toBeVisible();
  const ravi = page.getByRole("row").filter({ hasText: "ravi" });
  await expect(ravi).toContainText("None: changes reach them only in Ruleledger");
  await ravi.getByRole("button", { name: "Add email for ravi" }).click();
  await page.getByLabel("Email for ravi", { exact: true }).fill("ravi@contoso.example");
  await Promise.all([saved(page, "/contacts/ravi"), page.getByRole("button", { name: "Save email" }).click()]);
  expect((await last(page, "/contacts/ravi"))?.body).toEqual({ channel: "email", address: "ravi@contoso.example" });
  await expect(page.getByRole("row").filter({ hasText: "ravi" }).first()).toContainText("r***@contoso.example");
  await expect(page.getByLabel("Email for ravi", { exact: true })).toHaveCount(0);  // the editor closes once saved
});

test("client names, merging duplicates and catalogue suggestions", async ({ page }) => {
  await page.goto("/setup");
  await page.getByRole("tab", { name: "Clients and vendors" }).click();
  const nw = page.getByRole("listitem").filter({ hasText: "Northwind Infrastructure" }).first();
  await expect(nw).toContainText("Also written as: NW Infra");
  await nw.getByLabel("Add another way it is written").fill("NWI");
  await Promise.all([saved(page, "/entities/e1/aliases"), nw.getByRole("button", { name: "Add", exact: true }).click()]);
  await expect(nw).toContainText("NW Infra, NWI");
  await nw.getByLabel("Same as").selectOption("e2");
  await nw.getByLabel("Why they are the same").fill("Same GSTIN on invoices");
  await Promise.all([saved(page, "/entities/e1/merge"), nw.getByRole("button", { name: "Merge into Northwind Infrastructure" }).click()]);
  expect((await last(page, "/entities/e1/merge"))?.body).toEqual({ merge_id: "e2", rationale: "Same GSTIN on invoices" });
  await expect(page.getByText("Northwind Infra Ltd")).toHaveCount(0);

  await page.getByRole("tab", { name: "Catalogue suggestions" }).click();
  await expect(page.getByText("Payment terms · standard days")).toBeVisible();
  await Promise.all([saved(page, "/governance/catalog"), page.getByRole("button", { name: "Add to catalogue" }).click()]);
  expect((await last(page, "/governance/catalog"))?.body).toEqual({ topic: "Payment terms", label: "standard days", applicability: {} });
});

test("non-owners see neither Sources nor Setup", async ({ page }) => {
  await page.request.get(`${MOCK}/__role?role=reviewer`);
  await page.goto("/setup");
  await expect(page.getByText("Setup is for process owners")).toBeVisible();
  await page.goto("/sources");
  await expect(page.getByText("Sources are managed by process owners")).toBeVisible();
  if ((page.viewportSize()?.width ?? 0) >= 768) {
    const nav = page.getByRole("navigation", { name: "Main" });
    await expect(nav.getByRole("link", { name: "Review" })).toBeVisible();
    await expect(nav.getByRole("link", { name: "Setup" })).toHaveCount(0);
    await expect(nav.getByRole("link", { name: "Sources" })).toHaveCount(0);
  }
});

test("approval chains: see the current chain, set one up, and remove one", async ({ page }) => {
  await page.goto("/setup");
  await page.getByRole("tab", { name: "Approval chains" }).click();
  const high = page.getByLabel("High-risk changes");
  await expect(high).toContainText("1. Team lead: 1 of Priya Raman");
  await expect(high).toContainText("2. Client (client): 1 of Anita Rao (Northwind)");
  const normal = page.getByLabel("Normal changes");
  await expect(normal).toContainText("No chain: the final reviewer decides alone");
  await normal.getByRole("button", { name: "Set up a chain" }).click();
  const step = normal.getByLabel("Step 1");
  await step.getByLabel("Step name").fill("Manager");
  await expect(normal.getByRole("button", { name: "Save as the new chain" })).toBeDisabled();  // nobody chosen yet
  await step.getByLabel("Add a person", { exact: true }).fill("clerk");
  await expect(step.getByText("Nobody matches")).toBeVisible();  // employees don't approve
  await pick(step, "Add a person", "ravi");
  await step.getByLabel(/Deadline/).fill("2");
  // Wording-only fixes skip this chain; the final reviewer still approves them.
  await normal.getByLabel(/Wording-only fixes/).uncheck();
  await Promise.all([saved(page, "/approval-chains/normal"), normal.getByRole("button", { name: "Save as the new chain" }).click()]);
  expect((await last(page, "/approval-chains/normal"))?.body).toEqual({ name: "Normal changes chain", steps: [
    { position: 1, name: "Manager", members: ["ravi"], required: 1, deadline_days: 2, escalate_to: null, external: false, share_evidence: false,
      members_from: "fixed" }], applies_to: ["new", "change", "retirement"] });
  await expect(page.getByLabel("Normal changes")).toContainText("1. Manager: 1 of Ravi Kumar · 2 working days");
  await expect(page.getByLabel("Normal changes")).toContainText("Not for: wording-only fixes. These need only the final review.");
  // High-risk topics get no shortcut: wording-only fixes always go through their chain.
  await high.getByRole("button", { name: "Change this chain" }).click();
  const wording = high.getByLabel(/Wording-only fixes/);
  await expect(wording).toBeChecked();
  await expect(wording).toBeDisabled();
  await high.getByRole("button", { name: "Cancel" }).click();
  await high.getByLabel("Why remove it").fill("Client signs off by email now.");
  await Promise.all([saved(page, "/approval-chains/high/retirement"), high.getByRole("button", { name: "Remove chain" }).click()]);
  expect((await last(page, "/approval-chains/high/retirement"))?.body).toEqual({ rationale: "Client signs off by email now." });
  await expect(page.getByLabel("High-risk changes")).toContainText("No chain");
});

test("approval chains can follow the organisation: the proposer's manager, with a fallback", async ({ page }) => {
  await page.goto("/setup");
  await page.getByRole("tab", { name: "Approval chains" }).click();
  const normal = page.getByLabel("Normal changes");
  await normal.getByRole("button", { name: "Set up a chain" }).click();
  const step = normal.getByLabel("Step 1");
  await step.getByLabel("Step name").fill("Manager");
  await step.getByLabel("Who approves").selectOption("manager");
  await expect(step).toContainText("If the organisation names nobody who can approve here, ask");
  await pick(step, "Add a person", "priya");
  await Promise.all([saved(page, "/approval-chains/normal"), normal.getByRole("button", { name: "Save as the new chain" }).click()]);
  expect((await last(page, "/approval-chains/normal"))?.body).toEqual({ name: "Normal changes chain", steps: [
    { position: 1, name: "Manager", members: ["priya"], required: 1, deadline_days: 1, escalate_to: null, external: false, share_evidence: false,
      members_from: "manager" }], applies_to: ["new", "change", "wording", "retirement"] });
  await expect(page.getByLabel("Normal changes")).toContainText("1. Manager: The proposer's manager, otherwise Priya Raman");
});

test("client approvers: add one, and only client steps can include them", async ({ page }) => {
  await page.goto("/setup");
  await page.getByRole("tab", { name: "Client approvers" }).click();
  await expect(page.getByText("Anita Rao · Northwind")).toBeVisible();
  const form = page.getByLabel("Add a client approver");
  await form.getByLabel("Name").fill("Vikram Shah");
  await form.getByLabel("Company").fill("Contoso");
  await form.getByLabel("E-mail").fill("vikram@contoso.example");
  await Promise.all([saved(page, "/client-approvers"), form.getByRole("button", { name: "Add client approver" }).click()]);
  expect((await last(page, "/client-approvers"))?.body).toEqual({ display_name: "Vikram Shah", company: "Contoso", email: "vikram@contoso.example" });
  await expect(page.getByText("Vikram Shah · Contoso")).toBeVisible();

  await page.getByRole("tab", { name: "Approval chains" }).click();
  const high = page.getByLabel("High-risk changes");
  await expect(high).toContainText("1 of Anita Rao (Northwind)");
  const normal = page.getByLabel("Normal changes");
  await normal.getByRole("button", { name: "Set up a chain" }).click();
  const step = normal.getByLabel("Step 1");
  await expect(step.getByRole("checkbox", { name: "Anita Rao (Northwind)" })).toHaveCount(0);  // not a client step
  await step.getByRole("checkbox", { name: "Client step" }).check();
  await step.getByLabel("Step name").fill("Client");
  await step.getByRole("checkbox", { name: "Anita Rao (Northwind)" }).check();
  await step.getByRole("checkbox", { name: /read the source passages/ }).check();
  await Promise.all([saved(page, "/approval-chains/normal"), normal.getByRole("button", { name: "Save as the new chain" }).click()]);
  expect((await last(page, "/approval-chains/normal"))?.body).toEqual({ name: "Normal changes chain", steps: [
    { position: 1, name: "Client", members: ["client-1"], required: 1, deadline_days: 1, escalate_to: null, external: true, share_evidence: true,
      members_from: "fixed" }], applies_to: ["new", "change", "wording", "retirement"] });
});
