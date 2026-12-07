import { test, type Page } from "@playwright/test";
// Not part of CI: screenshots of every screen in light and dark for visual review, when SCREENSHOTS=1.
test.skip(!process.env.SCREENSHOTS, "screenshots only on request");

async function shoot(page: Page, name: string, tag: string) {
  await page.waitForTimeout(400);
  await page.screenshot({ path: `/tmp/tour/${name}-${tag}.png`, fullPage: true });
}

for (const theme of ["light", "dark"] as const) {
  test(`tour ${theme}`, async ({ page, request }, info) => {
    const tag = `${info.project.name}-${theme}`;
    await request.get("http://127.0.0.1:4010/__reset");
    await page.addInitScript((t) => localStorage.setItem("rl-theme", t), theme);
    await page.goto("/");
    await shoot(page, "01-ask-empty", tag);
    await page.getByLabel("Your question").fill("What is the price tolerance?");
    await page.getByRole("button", { name: "Ask" }).click();
    await page.getByRole("article", { name: "Answer" }).waitFor();
    await page.getByRole("button", { name: "Source 2" }).click();
    await shoot(page, "02-ask-answer", tag);
    await page.goto("/");
    await page.getByLabel("Your question").fill("Is TDS deducted on Contoso freight?");
    await page.getByRole("button", { name: "Ask" }).click();
    await page.getByRole("article", { name: "Not covered" }).waitFor();
    await shoot(page, "03-not-covered", tag);
    for (const [route, name] of [["/changes", "04-changes"], ["/review", "05-review"], ["/sources", "06-sources"], ["/capture", "07-capture"],
      ["/insights", "08-insights"], ["/setup", "09-setup"], ["/admin", "10-admin"]] as const) {
      await page.goto(route);
      await page.waitForLoadState("networkidle");
      await shoot(page, name, tag);
    }
    await page.goto(`/approve#t=${"L".repeat(43)}`);
    await page.waitForLoadState("networkidle");
    await shoot(page, "11-approve", tag);
  });
}
