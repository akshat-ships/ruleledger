import { pick } from "./people";
import { expect, test, type Page } from "@playwright/test";

import { MAX_BODY, apiPath, bodyLimit, isOriginalDownload, query, sameOrigin } from "../lib/proxy";

const MOCK = "http://127.0.0.1:4010/__calls";

async function calls(page: Page): Promise<{ method: string; path: string; auth: string | null; body: unknown }[]> {
  return (await page.request.get(MOCK)).json();
}

async function ask(page: Page, question: string) {
  await page.goto("/");
  await page.getByLabel("Your question").fill(question);
  await page.getByRole("button", { name: "Ask" }).click();
}

test("proxy rules", () => {
  expect(apiPath(["v1", "workspaces", "ap", "changes"], "ap")).toBe("/v1/workspaces/ap/changes");
  expect(apiPath(["v1", "admin", "people", "ravi", "suspension"], "ap")).toBe("/v1/admin/people/ravi/suspension");
  for (const bad of [["v1", "workspaces", "other", "changes"], ["v1", "workspaces", "ap"], ["v1", "workspaces", "ap", ".."],
    ["v1", "workspaces", "ap", "a%2fb"], ["v2", "workspaces", "ap", "x"], ["v1", "workspaces", "ap", "x\u0000"], ["v1", "admin"],
    ["v1", "admin", ".."], ["v1", "admin", "people", "a%2fb"]]) {
    expect(apiPath(bad, "ap")).toBeNull();
  }
  expect(sameOrigin("GET", null, "app.example")).toBe(true);
  expect(sameOrigin("POST", "https://app.example", "app.example")).toBe(true);
  expect(sameOrigin("POST", "https://evil.example", "app.example")).toBe(false);
  expect(sameOrigin("POST", null, "app.example")).toBe(false);
  expect(query("?limit=5&before=2026-01-01&Evil=x&%24x=1")).toBe("?limit=5&before=2026-01-01");
  expect(bodyLimit("/v1/workspaces/ap/governance/uploads/binary")).toBeGreaterThan(MAX_BODY);
  for (const other of ["/v1/workspaces/ap/governance/uploads", "/v1/workspaces/ap/governance/uploads/binary/x", "/v1/workspaces/ap/answers"]) {
    expect(bodyLimit(other)).toBe(MAX_BODY);
  }
  expect(isOriginalDownload("GET", "/v1/workspaces/ap/governance/uploads/u/reviews/r/original")).toBe(true);
  expect(isOriginalDownload("POST", "/v1/workspaces/ap/governance/uploads/u/reviews/r/original")).toBe(false);
  expect(isOriginalDownload("GET", "/v1/workspaces/ap/governance/uploads/u/reviews/r")).toBe(false);
});

test("only binary uploads may exceed the normal body limit", async ({ request }) => {
  const big = { title: "x", media_type: "text/plain", content: "a".repeat(1_100_000), request_key: "k", authorized: true };
  const headers = { Origin: "http://127.0.0.1:3100" };
  expect((await request.post("/api/rl/v1/workspaces/ap/governance/uploads", { headers, data: big })).status()).toBe(413);
  const binary = { title: "x", media_type: "application/pdf", payload_base64: "a".repeat(1_100_000), request_key: "k", authorized: true };
  expect((await request.post("/api/rl/v1/workspaces/ap/governance/uploads/binary", { headers, data: binary })).status()).toBe(202);
  const tooBig = { ...binary, payload_base64: "a".repeat(22_400_000) };  // over a 16 MiB document as base64
  expect((await request.post("/api/rl/v1/workspaces/ap/governance/uploads/binary", { headers, data: tooBig })).status()).toBe(413);
  const meta = encodeURIComponent(JSON.stringify({ title: "x", media_type: "application/pdf", request_key: "k2", authorized: true, size_bytes: 9,
    content_sha256: "0".repeat(64) }));
  const stream = { ...headers, "Content-Type": "application/octet-stream", "X-Ruleledger-Upload-Metadata": meta };
  expect((await request.post("/api/rl/v1/workspaces/ap/governance/uploads/stream", { headers: stream, data: Buffer.from("%PDF-1.4 ") })).status())
    .toBe(422);  // forwarded as bytes; the integrity check refuses a wrong digest
  expect((await request.post("/api/rl/v1/workspaces/ap/governance/uploads/stream", { headers: { ...stream, "Content-Type": "application/json" },
    data: Buffer.from("{}") })).status()).toBe(415);
  expect((await request.post("/api/rl/v1/workspaces/ap/governance/uploads/stream", { headers: { ...stream, "X-Ruleledger-Upload-Metadata": "" },
    data: Buffer.from("%PDF") })).status()).toBe(415);
});

test("an answer cites its sources and shows the older rule", async ({ page }) => {
  await ask(page, "What is the price tolerance?");
  await expect(page.getByRole("heading", { name: "What is the price tolerance?" })).toBeVisible();
  const answer = page.getByRole("article", { name: "Answer" });
  await expect(answer).toContainText("Price tolerance is 2% of line value.");
  await expect(answer.getByText("Price tolerance is 1% of line value.")).toHaveClass(/line-through/);  // older rule, struck through
  await answer.getByRole("button", { name: "Source 2" }).click();
  const rail = page.getByRole("complementary", { name: "Sources" });
  await expect(rail.getByRole("button", { name: /§2 Client terms/ })).toHaveClass(/bg-accent-tint/);
  await expect(rail).toContainText("client: Northwind");
  const sent = (await calls(page)).filter((c) => c.path === "/v1/workspaces/ap/answers" && c.method === "POST");
  expect(sent.at(-1)?.auth).toBe("Bearer e2e-dev-token");  // the proxy attached the token; the page never had it
});

test("an AI outage is said plainly: retried, then explained, never shown as not covered", async ({ page }) => {
  await page.request.get("http://127.0.0.1:4010/__reset");
  await ask(page, "What is the tolerance during the outage?");
  await expect(page.getByText(/The AI service didn't respond\. Trying again \(attempt 2 of 3\)/)).toBeVisible();
  const failed = page.getByRole("article", { name: "No answer prepared" });
  await expect(failed).toContainText("Answers are unavailable right now");
  await expect(failed).toContainText("This doesn't mean the rules don't cover your question.");
  await expect(page.getByRole("article", { name: "Not covered" })).toHaveCount(0);  // no "ask an expert" card for an outage
  await expect(failed.getByRole("button", { name: "Try again" })).toBeVisible();
  // Later visitors are warned before they ask.
  await page.goto("/");
  await expect(page.getByRole("status").filter({ hasText: "Answers are unavailable right now" })).toBeVisible();
  await page.request.get("http://127.0.0.1:4010/__reset");
});

test("an owner retires a rule from an answer's sources; it goes to review", async ({ page, request }) => {
  await ask(page, "What is the price tolerance?");
  const rail = page.getByRole("complementary", { name: "Sources" });
  await rail.getByRole("button", { name: "Retire this rule…" }).click();
  const form = rail.getByRole("group", { name: "Retire a rule" });
  await form.getByLabel("No longer applies from").fill("2026-01-01");
  await pick(form, "Reviewer (someone else)", "priya");
  await form.getByLabel("Why it ends (for the reviewer)").fill("Dropped in SOP v4.0");
  await form.getByRole("button", { name: "Send for review" }).click();
  await expect(form).toContainText("The end date must fall while the rule is in force");
  await form.getByLabel("No longer applies from").fill("2027-01-01");
  await form.getByRole("button", { name: "Send for review" }).click();
  await expect(rail.getByText("Retirement sent for review.")).toBeVisible();
  const sent = (await calls(page)).filter((c) => c.path === "/v1/workspaces/ap/governance/rules/retirement").pop();
  expect(sent?.body).toMatchObject({ retire_on: "2027-01-01", reviewer_id: "priya", rationale: "Dropped in SOP v4.0" });
  await request.get("http://127.0.0.1:4010/__role?role=employee");
  try {
    await ask(page, "What is the price tolerance?");
    await expect(page.getByRole("complementary", { name: "Sources" })).toContainText("Price tolerance");
    await expect(page.getByRole("button", { name: "Retire this rule…" })).toHaveCount(0);
  } finally {
    await request.get("http://127.0.0.1:4010/__role?role=owner");
  }
});

test("an expired session sends you to sign in and back; the account menu signs out", async ({ page }) => {
  await page.goto("/changes");
  if ((page.viewportSize()?.width ?? 0) >= 768) {
    await page.getByRole("button", { name: /^Account: owner/ }).click();
    await expect(page.getByRole("group", { name: "Account" }).getByRole("button", { name: "Sign out" })).toBeVisible();
  } else {
    await page.getByRole("button", { name: "Open menu" }).click();
    await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
  }
  await page.request.get("http://127.0.0.1:4010/__role?role=expired");
  try {
    await page.goto("/changes").catch(() => undefined);  // the sign-in redirect can abort the first load
    await page.waitForURL(/\/signin\?callbackUrl=%2Fchanges/);
    await expect(page.getByRole("button", { name: "Sign in with Microsoft" })).toBeVisible();
  } finally {
    await page.request.get("http://127.0.0.1:4010/__role?role=owner");
  }
});

test("an answer opened from a Teams link, with feedback", async ({ page }) => {
  await page.goto("/?job=from-teams");
  await expect(page.getByRole("heading", { name: "What is the price tolerance for Northwind?" })).toBeVisible();
  const answer = page.getByRole("article", { name: "Answer" });
  await expect(answer).toContainText("Price tolerance is 2% of line value.");
  await Promise.all([page.waitForResponse((r) => r.url().endsWith("/answers/from-teams/feedback")),
    answer.getByRole("button", { name: "Not right" }).click()]);
  await expect(answer.getByRole("status")).toContainText("The process owner sees answers marked");
  const feedback = (await calls(page)).filter((c) => c.path.endsWith("/answers/from-teams/feedback")).at(-1);
  expect(feedback?.body).toEqual({ helpful: false });
  await page.goto("/?job=gone");
  await expect(page.getByText("That answer is no longer available to you.")).toBeVisible();
});

test("a calculation shows its working", async ({ page }) => {
  await ask(page, "Does this invoice line pass the price check?");
  const answer = page.getByRole("article", { name: "Answer" });
  await expect(answer.getByText(/^Within tolerance/)).toHaveCount(1);  // the decision once, not twice
  await expect(answer.getByLabel("Passed")).toBeVisible();
  await expect(page.getByText("Limit (lower of the two)")).toBeVisible();
  await expect(page.getByText("₹500")).toBeVisible();
});

test("an uncovered question can be sent to an expert with consent", async ({ page }) => {
  await ask(page, "Is TDS deducted on Contoso freight?");
  const card = page.getByRole("article", { name: "Not covered" });
  await expect(card).toContainText("No approved rule covers this yet.");
  await expect(card).toContainText("Tax questions go to the Tax Desk.");
  await pick(card, "Who should answer?", "priya");
  const sendButton = card.getByRole("button", { name: "Send to Tax Desk" });
  await expect(sendButton).toBeDisabled();  // consent first
  await card.getByRole("checkbox").check();
  await sendButton.click();
  await expect(card).toContainText("Sent to the expert");
  const escalation = (await calls(page)).find((c) => c.path.endsWith("/escalation"));
  expect(escalation?.body).toEqual({ reviewer_id: "priya", consent: true });
});

test("changes: acknowledge, owner view and settings", async ({ page }) => {
  await page.goto("/changes");
  const high = page.getByRole("listitem").filter({ hasText: "Price tolerance: percent of line value" });
  await expect(high).toContainText("High risk");
  await expect(high.getByText("Price tolerance is 1% of line value.")).toHaveClass(/line-through/);
  await high.getByRole("button", { name: "Got it" }).click();
  await expect(high).toContainText("Acknowledged");
  await high.getByRole("button", { name: "Who has seen this" }).click();
  await expect(high).toContainText("1 of 4 have acknowledged this");
  await expect(high).toContainText("2 had an answer that relied on the earlier rule; 1 has asked again since. Not yet: meena");
  await expect(high.getByText(/Questions answered from this rule: 4 in the 14 days before, 9 in the 5 days since/)).toHaveClass(/text-pending/);
  await expect(high).toContainText("More than before: the change may not be clear.");
  const settings = page.getByRole("complementary", { name: "Notification settings" });
  await expect(settings.getByRole("combobox").first()).toHaveValue("daily_digest");
  await expect(settings).toContainText("No e-mail address is on file for you yet");
  await settings.getByRole("button", { name: "Follow all changes" }).click();
  await expect(settings.getByRole("button", { name: "Stop following all changes" })).toBeVisible();
});

test("the proxy refuses other workspaces and cross-site writes", async ({ page, request }) => {
  await page.goto("/");
  const before = (await calls(page)).length;
  expect((await request.get("/api/rl/v1/workspaces/other/changes")).status()).toBe(404);
  expect((await request.get("/api/rl/v1/workspaces/ap/%2e%2e/admin")).status()).toBe(404);
  const crossSite = await request.post("/api/rl/v1/workspaces/ap/subscriptions", {
    headers: { Origin: "https://evil.example", "Content-Type": "application/json" }, data: { topic: "*", active: true } });
  expect(crossSite.status()).toBe(403);
  expect((await request.post("/api/rl/v1/workspaces/ap/subscriptions", { headers: { Origin: "http://127.0.0.1:3100" }, data: "x" })).status()).toBe(415);
  // none reached the API (the page's own background reads aside: /me, the answer-service check, the Capture badge count)
  expect((await calls(page)).slice(before).filter((c) => !c.path.endsWith("/me") && !c.path.endsWith("/answer-service")
    && !c.path.endsWith("/my-proposals/unseen"))).toEqual([]);
});

test("security headers and layout without horizontal scrolling", async ({ page }) => {
  const response = await page.goto("/");
  expect(response?.headers()["content-security-policy"]).toContain("frame-ancestors 'none'");
  expect(response?.headers()["x-content-type-options"]).toBe("nosniff");
  await ask(page, "What is the price tolerance?");
  await expect(page.getByRole("article", { name: "Answer" })).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  const width = page.viewportSize()?.width ?? 0;
  if (width < 768) {
    await expect(page.getByRole("button", { name: "Open menu" })).toBeVisible();
    await expect(page.getByRole("navigation", { name: "Main" })).toBeHidden();
  } else {
    await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
  }
});

test("keyboard: skip link, account panel opens and Escape closes it", async ({ page }) => {
  test.skip((page.viewportSize()?.width ?? 0) < 768, "desktop sidebar");
  await page.goto("/changes");
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Skip to content" })).toBeFocused();
  const account = page.getByRole("button", { name: /^Account: owner/ });
  await account.focus();
  await page.keyboard.press("Enter");
  await expect(account).toHaveAttribute("aria-expanded", "true");
  await page.keyboard.press("Escape");
  await expect(account).toHaveAttribute("aria-expanded", "false");
  await expect(account).toBeFocused();
  await account.click();
  await page.getByRole("heading", { level: 1 }).click();
  await expect(account).toHaveAttribute("aria-expanded", "false");
});
