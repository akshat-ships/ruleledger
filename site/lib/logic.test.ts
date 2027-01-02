import { strict as assert } from "node:assert";
import { test } from "node:test";

import { hashPassword, issueSession, operators, readSession, verifyPassword } from "./auth.ts";
import { checkRequest, checkTenant, personalDomain } from "./validate.ts";

const good = {
  name: "Asha Mehta", work_email: "Asha.Mehta@Northwind.example", company: "Northwind Traders", role_title: "AP lead",
  company_size: "250 to 1,000", team: "Finance and accounts", suite: "Microsoft 365", message: "Our SOPs change by email.", privacy: true,
};

test("a complete request is accepted, trimmed and lower-cased", () => {
  const r = checkRequest({ ...good, name: "  Asha Mehta\u0007 " });
  assert.ok(r.ok);
  if (r.ok) assert.deepEqual([r.value.name, r.value.work_email], ["Asha Mehta", "asha.mehta@northwind.example"]);
});

test("each missing or wrong field says what to do", () => {
  const r = checkRequest({ ...good, work_email: "asha@", company_size: "huge", privacy: false, message: "x".repeat(2001) });
  assert.ok(!r.ok);
  if (!r.ok) assert.deepEqual(Object.keys(r.errors).sort(), ["company_size", "message", "privacy", "work_email"]);
});

test("personal mailboxes are flagged, company ones aren't", () => {
  assert.equal(personalDomain("someone@gmail.com"), true);
  assert.equal(personalDomain("asha@northwind.example"), false);
});

const tenant = {
  organization_name: "Northwind Traders", workspace_id: "ap", workspace_name: "Accounts payable",
  entra_tenant_id: "0F8FAD5B-D9CB-469F-A165-70867728950E", owner_object_id: "7c9e6679-7425-40de-944b-e07fc1f90ae7",
  monthly_budget_usd: "25", calls_per_minute: "30", extraction_model_id: "apac.anthropic.claude-sonnet-5",
};

test("a complete tenant becomes the exact block tenant_setup accepts", () => {
  const { tenant: t, errors } = checkTenant(tenant);
  assert.deepEqual(errors, {});
  assert.deepEqual(Object.keys(t!).sort(), ["calls_per_minute", "entra_tenant_id", "extraction_model_id", "monthly_budget_usd", "organization_name",
    "owner_object_id", "workspace_id", "workspace_name"]);
  assert.equal(t!.entra_tenant_id, "0f8fad5b-d9cb-469f-a165-70867728950e");
  assert.equal(t!.monthly_budget_usd, 25);
});

test("a partial tenant has no block and no errors; wrong values are named", () => {
  assert.deepEqual(checkTenant({ organization_name: "Northwind" }), { tenant: null, errors: {} });
  const { tenant: t, errors } = checkTenant({ ...tenant, workspace_id: "AP team", entra_tenant_id: "nope", calls_per_minute: "2.5", monthly_budget_usd: "0" });
  assert.equal(t, null);
  assert.deepEqual(Object.keys(errors).sort(), ["calls_per_minute", "entra_tenant_id", "monthly_budget_usd", "workspace_id"]);
});

test("passwords: hashed with scrypt, short ones refused, wrong ones rejected", () => {
  const h = hashPassword("correct horse battery");
  assert.ok(h.startsWith("scrypt$16384$"));
  assert.equal(verifyPassword("correct horse battery", h), true);
  assert.equal(verifyPassword("correct horse batterz", h), false);
  assert.equal(verifyPassword("x", "md5$abc"), false);
  assert.throws(() => hashPassword("short"));
});

test("sessions: genuine, unexpired and still-listed only", () => {
  const key = Buffer.from("k".repeat(32)), listed = operators(`akshat@rule.example=${hashPassword("correct horse battery")}`);
  const now = 1_800_000_000_000;
  const cookie = issueSession("Akshat@rule.example", now, key);
  assert.equal(readSession(cookie, now, key, listed), "akshat@rule.example");
  assert.equal(readSession(cookie, now + 13 * 3600_000, key, listed), null);  // expired after 12 hours
  assert.equal(readSession(cookie, now, Buffer.from("j".repeat(32)), listed), null);  // secret changed
  assert.equal(readSession(cookie, now, key, new Map()), null);  // operator removed
  const [email, exp] = cookie.split(".");
  assert.equal(readSession(`${email}.${Number(exp) + 999999}.${cookie.split(".")[2]}`, now, key, listed), null);  // tampered
});

test("the operator ping names the company and links the console, never the person (M58)", async () => {
  const { pingText, webhookUrl } = await import("./notify.ts");
  const text = pingText({ company: "Northwind *Traders*\n<b>", company_size: "250 to 1,000", suite: "Microsoft 365" }, "abc-123", "https://nekora.app/");
  assert.equal(text, "New access request: Northwind Traders b (250 to 1,000 people, Microsoft 365). Open the console: https://nekora.app/console/requests/abc-123");
  assert.ok(!text.includes("Asha") && !text.includes("@"));
  assert.equal(webhookUrl("https://hooks.slack.com/services/x")?.host, "hooks.slack.com");
  assert.equal(webhookUrl("http://127.0.0.1:3299/hook")?.port, "3299");  // local testing only
  for (const bad of [undefined, "", "http://hooks.example/x", "ftp://x", ["https://", "user:pw", "@hooks.example/x"].join(""), "not a url"]) assert.equal(webhookUrl(bad), null);
});
