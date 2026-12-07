import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
// Not part of CI: every page and tab in both themes: screenshots, accessibility (axe), console errors and failed
// requests. Run with SWEEP=1; findings go to /tmp/sweep/findings.json.
test.skip(!process.env.SWEEP, "sweep only on request");
test.setTimeout(240_000);

const PAGES = ["/", "/changes", "/review", "/sources", "/capture", "/insights", "/setup", "/admin", "/signin"];

for (const theme of ["light", "dark"] as const) {
  test(`sweep ${theme}`, async ({ page, request }, info) => {
    const tag = `${info.project.name}-${theme}`;
    const findings: Record<string, unknown>[] = [];
    const consoleErrors: string[] = [];
    page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(`${page.url()} ${m.text()}`); });
    page.on("pageerror", (e) => consoleErrors.push(`${page.url()} pageerror ${e.message}`));
    page.on("response", (r) => { if (r.status() >= 400 && r.url().includes("/api/rl/")) consoleErrors.push(`${page.url()} ${r.status()} ${r.url()}`); });
    await request.get("http://127.0.0.1:4010/__reset");
    await page.addInitScript((t) => localStorage.setItem("rl-theme", t), theme);
    const audit = async (name: string) => {
      await page.waitForTimeout(350);
      await page.screenshot({ path: `/tmp/sweep/${name}-${tag}.png`, fullPage: true });
      const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
      for (const v of result.violations) {
        findings.push({ screen: name, theme, id: v.id, impact: v.impact, help: v.help, nodes: v.nodes.slice(0, 4).map((n) => n.target.join(" ") + " :: " + n.failureSummary?.split("\n")[1]) });
      }
    };
    for (const path of PAGES) {
      await page.goto(path);
      await page.waitForLoadState("networkidle");
      const base = path === "/" ? "ask" : path.slice(1);
      await audit(`${base}-0`);
      const tabs = page.getByRole("tab");
      const count = await tabs.count();
      for (let i = 1; i < count; i++) {
        await tabs.nth(i).click();
        await page.waitForLoadState("networkidle");
        await audit(`${base}-${i}-${(await tabs.nth(i).innerText()).toLowerCase().replace(/[^a-z]+/g, "-").replace(/-+$/, "")}`);
      }
    }
    await page.goto("/");
    await page.getByLabel("Your question").fill("What is the price tolerance?");
    await page.getByRole("button", { name: "Ask", exact: true }).click();
    await page.getByRole("article", { name: "Answer" }).waitFor();
    await audit("ask-answer");
    await page.goto(`/approve#t=${"L".repeat(43)}`);
    await page.waitForLoadState("networkidle");
    await audit("approve");
    const fs = await import("node:fs");
    fs.writeFileSync(`/tmp/sweep/findings-${tag}.json`, JSON.stringify({ findings, consoleErrors }, null, 1));
    expect(true).toBe(true);
  });
}
