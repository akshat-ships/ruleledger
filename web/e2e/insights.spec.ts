import { expect, test } from "@playwright/test";

test("an owner sees how long changes take and where they waited", async ({ page }) => {
  await page.goto("/insights");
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
  await expect(page.getByRole("heading", { name: "Can people trust the answers" })).toBeVisible();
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
