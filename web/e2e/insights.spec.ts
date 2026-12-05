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
