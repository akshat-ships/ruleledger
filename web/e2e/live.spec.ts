import { test } from "@playwright/test";
// Not part of CI: the web app against a real synthetic-staging API (LIVE_URL). Records every failed API call and
// page error on every page and tab, so contract mismatches the mock hides show up.
test.skip(!process.env.LIVE_URL, "live sweep only on request");
test.setTimeout(240_000);
test("live sweep", async ({ page }) => {
  const base = process.env.LIVE_URL!;
  const problems: string[] = [];
  page.on("pageerror", (e) => problems.push(`${page.url()} pageerror ${e.message}`));
  page.on("console", (m) => { if (m.type() === "error") problems.push(`${page.url()} console ${m.text().slice(0, 300)}`); });
  page.on("response", async (r) => {
    if (r.url().includes("/api/rl/") && r.status() >= 400) problems.push(`${page.url()} ${r.request().method()} ${r.status()} ${r.url().replace(base, "")} ${(await r.text().catch(() => "")).slice(0, 200)}`);
  });
  for (const path of ["/", "/changes", "/review", "/sources", "/capture", "/insights", "/setup", "/admin"]) {
    await page.goto(base + path);
    await page.waitForTimeout(2500);
    const tabs = page.getByRole("tab");
    for (let i = 1; i < await tabs.count(); i++) {
      try {
        await tabs.nth(i).click({ timeout: 5000 });
      } catch {
        problems.push(`${page.url()} tab ${i} could not be clicked`);
        continue;
      }
      await page.waitForTimeout(2500);
      await page.screenshot({ path: `/tmp/live/${path.slice(1) || "ask"}-${i}.png`, fullPage: true });
    }
    await page.screenshot({ path: `/tmp/live/${path.slice(1) || "ask"}-0.png`, fullPage: true });
    require("node:fs").writeFileSync("/tmp/live/problems.txt", problems.join("\n"));
  }
  await page.goto(base + "/");
  await page.getByLabel("Your question").fill("How many days of annual leave do I get?");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await page.waitForTimeout(8000);
  await page.screenshot({ path: "/tmp/live/ask-answer.png", fullPage: true });
  require("node:fs").writeFileSync("/tmp/live/problems.txt", problems.join("\n"));
});
