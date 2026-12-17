import { expect, test } from "@playwright/test";

test("an owner sees how long changes take and where they waited", async ({ page }) => {
  await page.goto("/insights");
  await page.getByRole("tab", { name: "Lead time" }).click();
  const summary = page.getByLabel("Summary");
  await expect(summary).toContainText("7 days");  // median of 2
  await expect(summary).toContainText("13.5 days");
  await expect(summary).toContainText("50%");
  const published = page.getByRole("list", { name: "Published changes" });
  const slow = published.getByRole("listitem").filter({ hasText: "Kestrel payment terms" }).first();
  await expect(slow).toContainText("13.5 days");
  await expect(slow).toContainText("Waited longest on turning it into a proposed rule.");
  await expect(slow).toContainText("acknowledged by 2 of 6");
  await expect(page.getByRole("list", { name: "Still waiting" })).toContainText("waiting on Client · 2.1 days since it was said");
  await expect(page.getByText("3 more changes were found in conversations")).toBeVisible();
  await page.getByLabel("Period").selectOption("30");
  await expect(summary).toBeVisible();
});

test("an owner sees whether answers are trusted, and which week to look into", async ({ page }) => {
  await page.goto("/insights");
  await page.getByRole("tab", { name: "Answers" }).click();
  await expect(page.getByText("Whether people can trust the answers.")).toBeVisible();
  await expect(page.getByText("Not covered by a rule")).toBeVisible();
  await expect(page.getByText("13%").first()).toBeVisible();  // not covered and "not right" both round to 13%
  await expect(page.getByText("2 waiting, oldest 30 h")).toBeVisible();
  const weeks = page.getByRole("region", { name: "Answers week by week" });
  const flagged = weeks.getByRole("row", { name: /30 Nov 2026/ });
  await expect(flagged.getByLabel("Rose after changes were published")).toBeVisible();
  await expect(flagged).toContainText("30% (6 of 20)");
  await expect(weeks.getByRole("row", { name: /16 Nov 2026/ }).getByLabel("Rose after changes were published")).toHaveCount(0);
  await expect(weeks.getByRole("row", { name: /7 Dec 2026/ }).getByLabel("Rose after changes were published")).toHaveCount(0);  // fell
});

test("the value page: the funnel, what people got, and the baseline compared with now", async ({ page }) => {
  await page.request.get("http://127.0.0.1:4010/__reset");
  await page.goto("/insights");
  const funnel = page.getByRole("list", { name: "From messages to live rules" });
  await expect(funnel.getByRole("listitem").nth(0)).toContainText("1. Messages read");
  await expect(funnel.getByRole("listitem").nth(0)).toContainText("1,240");
  await expect(funnel.getByRole("listitem").nth(5)).toContainText("6. Approved and live");
  await expect(funnel.getByRole("listitem").nth(5)).toContainText("3 not approved");
  await expect(page.getByText("Caught on the way: 2 pairs of rules that disagree, 1 rule whose source was replaced.")).toBeVisible();
  await expect(page.getByText("Questions answered from the rules", { exact: true })).toBeVisible();
  const compare = page.getByRole("list", { name: "Before the pilot and now" });
  const experts = compare.getByRole("listitem").filter({ hasText: "Questions sent to an expert each week" });
  await expect(experts).toContainText("Measured by Ruleledger in this period");
  await expect(experts).toContainText("-7.5 a week");
  const lookup = compare.getByRole("listitem").filter({ hasText: "Minutes to find the current rule" });
  await expect(lookup).toContainText("Not measured inside Ruleledger");
  await expect(lookup).toContainText("About 42.4 hours of looking saved (estimate:");
  // Record the rework baseline, with the owner's own later number.
  const rework = compare.getByRole("listitem").filter({ hasText: "Items reworked each month" });
  await rework.getByRole("button", { name: "Record the baseline" }).click();
  const form = rework.getByLabel(/Baseline for/);
  await form.getByLabel(/Before the pilot/).fill("14");
  await form.getByLabel(/^Measured on/).fill("2026-11-01");
  await form.getByLabel(/How it was measured/).fill("Rework log, October");
  await form.getByLabel(/^Now \(/).fill("5");
  await form.getByLabel("Now measured on").fill("2026-12-15");
  await Promise.all([page.waitForResponse((r) => r.url().includes("/value/baselines/rework_per_month")), form.getByRole("button", { name: "Save baseline" }).click()]);
  const calls = await (await page.request.get("http://127.0.0.1:4010/__calls")).json();
  const put = calls.find((c: { path: string }) => c.path.endsWith("/value/baselines/rework_per_month"));
  expect(put?.body).toEqual({ before: 14, basis: "Rework log, October", measured_on: "2026-11-01", now_value: 5, now_measured_on: "2026-12-15" });
  await expect(compare.getByRole("listitem").filter({ hasText: "Items reworked each month" })).toContainText("Your own measurement, 15 Dec 2026");
});
