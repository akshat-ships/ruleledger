import { expect, test, type Page } from "@playwright/test";

const MOCK = "http://127.0.0.1:4010";
type Call = { method: string; path: string; body: Record<string, unknown> | null };
const calls = async (page: Page): Promise<Call[]> => (await page.request.get(`${MOCK}/__calls`)).json();

test.beforeEach(async ({ request }) => { await request.get(`${MOCK}/__reset`); });

test("only administrators see Administration", async ({ page, request }) => {
  const menu = async () => { if ((page.viewportSize()?.width ?? 1440) < 768) await page.getByRole("button", { name: "Open menu" }).click(); };
  await page.goto("/");
  await menu();
  await expect(page.getByRole("link", { name: "Administration" })).toBeVisible();
  await request.get(`${MOCK}/__role?role=employee`);
  await page.goto("/admin");
  await menu();
  await expect(page.getByRole("link", { name: "Changes" }).first()).toBeVisible();
  await expect(page.getByRole("link", { name: "Administration" })).toHaveCount(0);
  await expect(page.getByText("For organization administrators")).toBeVisible();
});

test("an administrator suspends with a reason, sees it, and lifts it", async ({ page }) => {
  await page.goto("/admin");
  await page.getByRole("tab", { name: "Access" }).click();
  await expect(page.getByRole("button", { name: "Person owner" })).toContainText("Process owner in Accounts payable");
  await page.getByRole("button", { name: "Person ravi" }).click();
  const access = page.getByRole("region", { name: "Access" });
  const suspend = access.getByRole("button", { name: "Suspend now" });
  await expect(suspend).toBeDisabled();
  await access.getByLabel("Reason (recorded)").fill("Lost laptop");
  await access.getByLabel("Ticket or incident reference").fill("INC-42");
  await suspend.click();
  await expect(page.getByRole("button", { name: "Person ravi" })).toContainText("Suspended");
  const sent = (await calls(page)).find((c) => c.path === "/v1/admin/people/ravi/suspension");
  expect(sent?.body).toEqual({ reason: "Lost laptop", reference: "INC-42" });  // no actor: the API takes it from the sign-in
  await expect(access).toContainText("Lost laptop");
  await expect(page.getByRole("region", { name: "Linked accounts" })).toContainText("Lift the suspension before linking accounts");
  await access.getByLabel("Reason (recorded)").fill("Laptop found");
  await access.getByRole("button", { name: "Lift suspension" }).click();
  await expect(page.getByRole("button", { name: "Person ravi" })).toContainText("Active");
});

test("an administrator links and unlinks chat accounts; a taken account needs an explicit move", async ({ page }) => {
  await page.goto("/admin");
  await page.getByRole("tab", { name: "Access" }).click();
  await page.getByRole("button", { name: "Person meena" }).click();
  const chat = page.getByRole("region", { name: "Linked accounts" });
  await chat.getByLabel("Microsoft object ID").fill("0f0f0f0f-1111-2222-3333-444444444444");
  await chat.getByRole("button", { name: "Link account" }).click();
  await expect(chat).toContainText("linked to someone else; choose to move it");
  await chat.getByLabel("Move it here if it is linked to someone else").check();
  await chat.getByRole("button", { name: "Link account" }).click();
  await expect(chat.getByRole("button", { name: /Unlink Teams/ })).toBeVisible();
  await chat.getByLabel("Link an account").selectOption("slack");
  await chat.getByLabel("Slack workspace ID (starts with T)").fill("T0RULES1");
  await chat.getByLabel("Slack member ID (starts with U or W)").fill("U0MEENA");
  await chat.getByRole("button", { name: "Link account" }).click();
  await chat.getByRole("button", { name: "Unlink Slack U0MEENA" }).click();
  await expect(chat.getByRole("button", { name: "Unlink Slack U0MEENA" })).toHaveCount(0);
  await chat.getByLabel("Link an account").selectOption("google");
  await chat.getByLabel("Google account ID (digits)").fill("100000000000000000003");
  await chat.getByRole("button", { name: "Link account" }).click();
  await expect(chat.getByRole("button", { name: "Unlink Google 100000000000000000003" })).toBeVisible();
  const unlink = (await calls(page)).filter((c) => c.path === "/v1/admin/accounts" && c.body?.active === false).pop();
  expect(unlink?.body).toEqual({ workspace_id: "ap", kind: "slack", account: "U0MEENA", slack_team: "T0RULES1", active: false });
});

test("group roles, retention and service health", async ({ page }) => {
  await page.goto("/admin");
  await page.getByRole("tab", { name: "Groups" }).click();
  const group = page.getByLabel("Group AP Reviewers");
  await group.getByLabel("Role").selectOption("reviewer");
  await group.getByRole("button", { name: "Save" }).click();
  await expect(group).toContainText("Reviewer in Accounts payable");  // the workspace by name, not ID
  await page.getByRole("tab", { name: "Retention" }).click();
  await expect(page.getByText("Not set: nothing is removed automatically")).toBeVisible();
  const save = page.getByRole("region", { name: "Retention periods" }).getByRole("button", { name: "Save" });
  await page.getByLabel("Questions and answers (days, 30–3650)").fill("10");
  await page.getByLabel("Notifications sent (days, 30–3650)").fill("90");
  await page.getByLabel("Rejected uploads (days, 7–3650)").fill("30");
  await expect(save).toBeDisabled();
  await page.getByLabel("Questions and answers (days, 30–3650)").fill("365");
  await save.click();
  await expect(page.getByText(/Set by owner/)).toBeVisible();
  // Per source: removing sooner asks first and names what goes; keeping longer doesn't.
  const sources = page.getByRole("list", { name: "Retention per source" });
  const inbox = sources.getByRole("listitem").filter({ hasText: "AP shared inbox" });
  await inbox.getByLabel("Unused content").selectOption("90");
  await inbox.getByRole("button", { name: "Save" }).click();
  await expect(inbox.getByRole("alert")).toContainText("more than 90 days ago and isn't part of a rule is permanently removed");
  await inbox.getByRole("button", { name: "Remove after 90 days" }).click();
  await expect(inbox).toContainText("set by owner");
  const put = (await calls(page)).filter((c) => c.method === "PUT" && c.path.endsWith("/retention/sources/connection/conn-mail"));
  expect(put.at(-1)?.body).toEqual({ unused_days: 90 });
  const notices = sources.getByRole("listitem").filter({ hasText: "Client notices" });
  await expect(notices).toContainText("set by Priya Raman");
  await notices.getByLabel("Unused content").selectOption("");
  await notices.getByRole("button", { name: "Save" }).click();  // keeping everything needs no confirmation
  await expect(notices.getByRole("alert")).toHaveCount(0);
  await expect.poll(async () => (await calls(page)).filter((c) => c.path.endsWith("/forwarding_address/addr-1")).at(-1)?.body).toEqual({ unused_days: null });
  await page.getByRole("tab", { name: "Service health" }).click();
  await expect(page.getByText("Needs a look: documents that failed; AI calls that failed, last hour.")).toBeVisible();
  await expect(page.getByText("42%")).toBeVisible();
  const where = page.getByRole("region", { name: "Where AI runs" });
  await expect(where).toContainText("text was processed in United States (US Data Zone)");
  await expect(where.getByRole("row", { name: /Finding rules in documents claude-sonnet-5-5 Microsoft Foundry/ })).toContainText("412 (3 failed)");
});

test("people come from Microsoft: sync, health, departments, search and groups", async ({ page }) => {
  await page.goto("/admin");
  await expect(page.getByText("Not synced yet")).toBeVisible();
  await page.getByRole("button", { name: "Sync now" }).click();
  await expect(page.getByText("In step with Microsoft")).toBeVisible();
  const departments = page.getByRole("region", { name: "Departments" });
  await expect(departments).toContainText("Finance");
  await expect(page.getByText("Fill these in Microsoft Entra")).toBeVisible();  // one person has no department
  const people = page.getByRole("region", { name: "People" });
  await people.getByPlaceholder("Name, email or job title").fill("anita");
  await expect(people.getByRole("row")).toHaveCount(2);
  await expect(people).toContainText("Rahul Mehta");  // her manager
  await people.getByPlaceholder("Name, email or job title").fill("");
  await people.getByLabel("Department").selectOption("none");
  await expect(people).toContainText("Neha Kapoor");
  const groups = page.getByRole("region", { name: "Groups from Microsoft" });
  await groups.getByLabel("Find a group in Microsoft").fill("AP");
  await groups.getByRole("button", { name: "Search" }).click();
  await groups.getByRole("button", { name: "Bring in" }).click();
  await expect(groups.getByText("AP reviewers")).toHaveCount(2);
  const put = (await calls(page)).find((c) => c.path === "/v1/admin/directory/groups");
  expect(put?.body).toEqual({ entra_group_id: "99999999-8888-7777-6666-555555555555", name: "AP reviewers", active: true });
});
