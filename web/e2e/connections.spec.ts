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
  const card = (name: string) => list.getByRole("listitem").filter({ hasText: name });
  await expect(card("ap-changes inbox")).toContainText("Readable by: Members of AP Team");
  await expect(card("AP floor").getByRole("alert")).toContainText("3 failed attempts (the provider asked us to slow down)");
  // What each one reads, whether it keeps up, and what the noise filter did with it.
  await expect(card("AP floor")).toContainText("New and edited messages in this channel's threads: 19:apfloor@thread.tacv2");
  await expect(card("AP floor")).toContainText("Checked 4 min ago · checks every minute");
  await expect(card("AP floor")).toContainText("Last new or changed item 30 min ago · 9 items this week · 42 items in all");
  await expect(card("AP floor")).toContainText("Last 30 days, of 181 messages: 4 possible rule changes went to review, 6 questions, 51 discussion, 120 set aside as noise.");
  await expect(card("Northwind floor").getByRole("alert")).toContainText("Behind schedule: last checked 3 h ago. It normally checks every minute.");
  await expect(card("Northwind floor")).toContainText("3 items are waiting to be processed.");
  await expect(card("Northwind floor")).toContainText("No messages sorted in the last 30 days.");
  await expect(card("ap-changes inbox")).toContainText("Nothing new seen yet · 12 items in all");
  await expect(page.getByLabel("Connections at a glance")).toContainText("3 connections: 3 live.");
  await expect(page.getByLabel("Connections at a glance")).toContainText("2 need attention");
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
  // The approving administrator sees what the mailbox would read, including its sender filter.
  const mailbox = queue.getByRole("listitem").filter({ hasText: "Client inbox" });
  await expect(mailbox).toContainText("Mail arriving in this shared mailbox folder");
  await expect(mailbox).toContainText("Mail read from: northwind.example");
  const kestrel = queue.getByRole("listitem").filter({ hasText: "Kestrel channel" });
  const approve = kestrel.getByRole("button", { name: "Approve", exact: true });
  await expect(approve).toBeDisabled();
  for (const box of await kestrel.getByRole("checkbox").all()) await box.check();
  await approve.click();
  await expect(kestrel).toHaveCount(0);
  const decided = (await calls(page)).find((c) => c.path.endsWith("/microsoft-admin-reviews/req-9"));
  expect(decided?.body).toEqual({ approved: true, consent_verified: true, collection_verified: true, identity_mapping_verified: true });
});

test("an owner pauses and resumes a connection, and keeps rules by pausing instead of disconnecting", async ({ page }) => {
  await page.goto("/sources");
  await page.getByRole("tab", { name: "Connections" }).click();
  const slack = page.getByRole("list", { name: "Connections" }).getByRole("listitem").filter({ hasText: "Northwind floor" });
  await slack.getByRole("button", { name: "Pause" }).click();
  await expect(slack).toContainText("Paused since");
  await expect(slack).toContainText("what was read stays citable");
  await slack.getByRole("button", { name: "Resume" }).click();
  await expect(slack).not.toContainText("Paused since");
  const pauses = (await calls(page)).filter((c) => c.path.endsWith("/connections/req-2/pause")).map((c) => c.body);
  expect(pauses).toEqual([{ paused: true }, { paused: false }]);
  await slack.getByRole("button", { name: "Disconnect…" }).click();
  const confirm = slack.getByRole("group", { name: "Disconnect this connection" });
  await expect(confirm).toContainText("2 current rules quote it and will stop being answered");
  await expect(confirm).toContainText("Northwind pays MSME vendors within 45 days.");
  await confirm.getByRole("button", { name: "Pause instead" }).click();
  await expect(slack).toContainText("Paused since");
  expect((await calls(page)).some((c) => c.path.endsWith("/disconnect"))).toBe(false);
});

test("disconnecting needs a reason and the impact acknowledged, and is refused if the impact changed", async ({ page }) => {
  await page.goto("/sources");
  await page.getByRole("tab", { name: "Connections" }).click();
  const slack = page.getByRole("list", { name: "Connections" }).getByRole("listitem").filter({ hasText: "Northwind floor" });
  await slack.getByRole("button", { name: "Disconnect…" }).click();
  const confirm = slack.getByRole("group", { name: "Disconnect this connection" });
  const go = confirm.getByRole("button", { name: "Disconnect for good" });
  await expect(go).toBeDisabled();
  await confirm.getByLabel("Why disconnect?").fill("Channel archived; client moved to email");
  await expect(go).toBeDisabled();
  await confirm.getByRole("checkbox").check();
  await page.request.get(`${MOCK}/__impact?rules=3`);  // a rule was published from it meanwhile
  await go.click();
  await expect(slack.getByRole("alert").filter({ hasText: "current rules now quote" })).toContainText("3 current rules now quote this connection, not 2");
  await expect(confirm).toContainText("3 current rules quote it");
  await confirm.getByRole("checkbox").check();
  await go.click();
  await expect(slack).toContainText("Disconnected");
  await expect(slack.getByRole("button", { name: "Pause" })).toHaveCount(0);
  const sent = (await calls(page)).filter((c) => c.path.endsWith("/connections/req-2/disconnect")).map((c) => c.body);
  expect(sent).toEqual([{ expected_rules: 2, reason: "Channel archived; client moved to email" },
    { expected_rules: 3, reason: "Channel archived; client moved to email" }]);
});

test("an owner creates a forwarding address for a client, then stops it", async ({ page }) => {
  await page.request.get(`${MOCK}/__reset`);
  await page.goto("/sources");
  await page.getByRole("tab", { name: "Connections" }).click();
  const form = page.getByRole("region", { name: "Forwarding addresses" }).getByLabel("New forwarding address");
  const create = form.getByRole("button", { name: "Create address" });
  await form.getByLabel("Name").fill("Northwind changes");
  await form.getByLabel("Sender domains allowed").fill("northwind.com, not a domain");
  await form.getByLabel("Who can read what arrives").selectOption("workspace");
  await create.click();
  await expect(form.getByRole("alert")).toContainText("List the sender domains");
  await form.getByLabel("Sender domains allowed").fill("northwind.com, kestrel.in");
  await create.click();
  const item = page.getByRole("list", { name: "Addresses" }).getByRole("listitem").first();
  await expect(item).toContainText("northwind-changes-a1b2c3d4e5@in.ruleledger.test");
  await expect(item).toContainText("From northwind.com, kestrel.in · readable by everyone in the workspace");
  const sent = (await calls(page)).filter((c) => c.method === "POST" && c.path.endsWith("/inbound-addresses")).pop();
  expect(sent?.body).toEqual({ label: "Northwind changes", allowed_domains: ["northwind.com", "kestrel.in"], audience: "workspace" });
  await item.getByRole("button", { name: "Stop accepting mail" }).click();
  await expect(item).toContainText("Stopped");
});

test("an owner limits a mailbox to client domains when asking for it, and narrows a live one with a warning", async ({ page }) => {
  await page.goto("/sources");
  await page.getByRole("tab", { name: "Connections" }).click();
  const form = page.getByLabel("Connect a source");
  await form.getByLabel("What to connect").selectOption("microsoft-mailbox");
  await form.getByLabel("Name it").fill("Client mail");
  await form.getByLabel("Identifier").fill("33333333-3333-4333-8333-333333333333!!INBOX1");
  const senders = form.getByLabel("Only read mail from these domains (optional)");
  await senders.fill("northwind.example, not a domain");
  await expect(form.getByRole("alert")).toContainText("Not a domain: a, domain, not");
  await expect(form.getByRole("button", { name: "Request this connection" })).toBeDisabled();
  await senders.fill("@Northwind.example, kestrel.example");
  await form.getByRole("button", { name: "Request this connection" }).click();
  const list = page.getByRole("list", { name: "Connections" });
  await expect(list.getByRole("listitem").filter({ hasText: "Client mail" })).toContainText("Mail read from: kestrel.example, northwind.example");
  const sent = (await calls(page)).filter((c) => c.path.endsWith("/governance/connections") && c.method === "POST").pop();
  expect(sent?.body).toMatchObject({ provider: "microsoft-mailbox", sender_domains: ["kestrel.example", "northwind.example"] });

  const live = list.getByRole("listitem").filter({ hasText: "ap-changes inbox" });
  await expect(live).toContainText("Mail read from: all senders");
  await live.getByRole("button", { name: "Change" }).click();
  const editor = live.getByRole("group", { name: "Whose mail is read" });
  await editor.getByLabel("Only read mail from these domains").fill("northwind.example");
  await expect(editor).toContainText("Mail already read from senders outside these domains stops being used");
  await editor.getByRole("button", { name: "Save" }).click();
  await expect(live).toContainText("Mail read from: northwind.example");
  const put = (await calls(page)).filter((c) => c.path.endsWith("/connections/req-3/sender-domains")).pop();
  expect(put?.body).toEqual({ domains: ["northwind.example"] });
  await expect(list.getByRole("listitem").filter({ hasText: "Northwind floor" })).not.toContainText("Mail read from");  // Slack: no filter
});
