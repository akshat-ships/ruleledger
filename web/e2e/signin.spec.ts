import { expect, test } from "@playwright/test";

test("the sign-in page is branded, explains errors and has no app chrome", async ({ page }) => {
  await page.goto("/signin?error=AccessDenied&callbackUrl=%2Fchanges");
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await expect(page.getByRole("alert").filter({ hasText: "not allowed in" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Sign in with Microsoft" })).toBeEnabled();
  await expect(page.getByRole("navigation")).toHaveCount(0);
});

test("an unknown sign-in error still says what to do", async ({ page }) => {
  await page.goto("/signin?error=Weird");
  await expect(page.getByRole("alert").filter({ hasText: "tell your administrator" })).toBeVisible();
});
