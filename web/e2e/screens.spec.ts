import { test } from "@playwright/test";
// Not part of CI: writes screenshots for visual review when SCREENSHOTS=1.
test.skip(!process.env.SCREENSHOTS, "screenshots only on request");
test("screens", async ({ page }, info) => {
  const tag = info.project.name;
  await page.goto("/");
  await page.getByLabel("Your question").fill("What is the price tolerance?");
  await page.getByRole("button", { name: "Ask" }).click();
  await page.getByRole("article", { name: "Answer" }).waitFor();
  await page.getByRole("button", { name: "Source 2" }).click();
  await page.screenshot({ path: `/tmp/shots/ask-${tag}.png`, fullPage: true });
  await page.goto("/");
  await page.getByLabel("Your question").fill("Does this invoice line pass the price check?");
  await page.getByRole("button", { name: "Ask" }).click();
  await page.getByRole("article", { name: "Answer" }).waitFor();
  await page.screenshot({ path: `/tmp/shots/calc-${tag}.png`, fullPage: true });
  await page.goto("/");
  await page.getByLabel("Your question").fill("Is TDS deducted on Contoso freight?");
  await page.getByRole("button", { name: "Ask" }).click();
  await page.getByRole("article", { name: "Not covered" }).waitFor();
  await page.screenshot({ path: `/tmp/shots/notcovered-${tag}.png`, fullPage: true });
  await page.goto("/changes");
  await page.getByText("Price tolerance: percent of line value").waitFor();
  await page.screenshot({ path: `/tmp/shots/changes-${tag}.png`, fullPage: true });
});
