import type { Locator, Page } from "@playwright/test";

/** Choose a person in a PersonPicker (M38): type part of their name, then click the match. */
export async function pick(scope: Page | Locator, label: string, text: string) {
  await scope.getByLabel(label, { exact: true }).fill(text);
  await scope.getByRole("listbox", { name: `${label}: matches` }).getByRole("option", { name: new RegExp(text, "i") }).first().click();
}
