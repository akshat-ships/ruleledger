/**
 * Checks for what comes in from the public form and the operator console. Pure functions, so they are unit-tested
 * without a database. The onboarding checks mirror backend/src/ruleledger/tenant_setup.py exactly: the block this
 * site produces is pasted into the deployment secret, and the migration task refuses anything tenant_setup refuses.
 */

export const SIZES = ["Under 50", "50 to 250", "250 to 1,000", "1,000 to 5,000", "Over 5,000"] as const;
export const TEAMS = ["Finance and accounts", "Shared services or operations", "Compliance or risk", "HR", "IT", "Other"] as const;
export const SUITES = ["Microsoft 365", "Google Workspace", "Both", "Neither"] as const;
// Bump when the privacy notice changes; each request records the version its sender agreed to.
export const PRIVACY_VERSION = "2026-12-18";

export type AccessRequest = {
  name: string; work_email: string; company: string; role_title: string; company_size: (typeof SIZES)[number];
  team: (typeof TEAMS)[number]; suite: (typeof SUITES)[number]; message: string;
};

export type Checked<T> = { ok: true; value: T } | { ok: false; errors: Record<string, string> };

const text = (v: unknown) => (typeof v === "string" ? v.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g, "").trim() : "");
const EMAIL = /^[^\s@<>()[\]\\,;:"]{1,64}@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/i;
// Personal mailboxes are accepted but flagged for the operator: design partners are companies.
const PERSONAL = new Set(["gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.in", "outlook.com", "hotmail.com", "live.com", "icloud.com",
  "proton.me", "protonmail.com", "rediffmail.com", "aol.com", "zoho.com", "gmx.com"]);

export function personalDomain(email: string): boolean {
  return PERSONAL.has(email.split("@")[1]?.toLowerCase() ?? "");
}

export function checkRequest(input: Record<string, unknown>): Checked<AccessRequest> {
  const errors: Record<string, string> = {};
  const name = text(input.name), company = text(input.company), role = text(input.role_title), message = text(input.message);
  const email = text(input.work_email).toLowerCase();
  if (name.length < 2 || name.length > 120) errors.name = "Enter your name.";
  if (!EMAIL.test(email) || email.length > 254) errors.work_email = "Enter a work email address, like name@company.com.";
  if (company.length < 2 || company.length > 160) errors.company = "Enter your company's name.";
  if (role.length < 2 || role.length > 120) errors.role_title = "Enter your role.";
  const size = SIZES.find((s) => s === input.company_size);
  if (!size) errors.company_size = "Choose your company's size.";
  const team = TEAMS.find((s) => s === input.team);
  if (!team) errors.team = "Choose the team that would use it first.";
  const suite = SUITES.find((s) => s === input.suite);
  if (!suite) errors.suite = "Choose what your company uses for email and documents.";
  if (message.length > 2000) errors.message = "Keep this under 2,000 characters.";
  if (input.privacy !== true && input.privacy !== "on") errors.privacy = "Confirm you've read how we use these details.";
  if (Object.keys(errors).length || !size || !team || !suite) return { ok: false, errors };
  return { ok: true, value: { name, work_email: email, company, role_title: role, company_size: size, team, suite, message } };
}

/* ------------------------------------------------------------------ onboarding: the deployment's tenant block */

export type Tenant = {
  organization_name: string; workspace_id: string; workspace_name: string; entra_tenant_id: string; owner_object_id: string;
  monthly_budget_usd: number; calls_per_minute: number; extraction_model_id: string;
};
export const TENANT_KEYS: (keyof Tenant)[] = ["organization_name", "workspace_id", "workspace_name", "entra_tenant_id", "owner_object_id",
  "monthly_budget_usd", "calls_per_minute", "extraction_model_id"];

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The same rules as tenant_setup.validate; field-level messages for the console. Empty fields are "not yet", not errors. */
export function checkTenant(input: Partial<Record<keyof Tenant, unknown>>): { tenant: Tenant | null; errors: Partial<Record<keyof Tenant, string>> } {
  const errors: Partial<Record<keyof Tenant, string>> = {};
  const present = (k: keyof Tenant) => input[k] !== undefined && input[k] !== null && input[k] !== "";
  for (const k of ["organization_name", "workspace_name", "extraction_model_id"] as const) {
    if (present(k) && (typeof input[k] !== "string" || !text(input[k]) || text(input[k]).length > 200)) errors[k] = "1 to 200 characters.";
  }
  if (present("workspace_id") && (typeof input.workspace_id !== "string" || !/^[a-z0-9][a-z0-9-]{0,62}$/.test(input.workspace_id))) {
    errors.workspace_id = "Lowercase letters, digits and hyphens, starting with a letter or digit.";
  }
  for (const k of ["entra_tenant_id", "owner_object_id"] as const) {
    if (present(k) && (typeof input[k] !== "string" || !UUID.test(input[k] as string))) errors[k] = "A GUID, like 0f8fad5b-d9cb-469f-a165-70867728950e.";
  }
  const budget = Number(input.monthly_budget_usd), rate = Number(input.calls_per_minute);
  if (present("monthly_budget_usd") && !(Number.isFinite(budget) && budget > 0 && budget <= 10000)) errors.monthly_budget_usd = "More than 0 and at most 10,000.";
  if (present("calls_per_minute") && !(Number.isInteger(rate) && rate >= 1 && rate <= 1000)) errors.calls_per_minute = "A whole number from 1 to 1,000.";
  const complete = TENANT_KEYS.every(present);
  if (!complete || Object.keys(errors).length) return { tenant: null, errors };
  return {
    tenant: {
      organization_name: text(input.organization_name), workspace_id: input.workspace_id as string, workspace_name: text(input.workspace_name),
      entra_tenant_id: (input.entra_tenant_id as string).toLowerCase(), owner_object_id: (input.owner_object_id as string).toLowerCase(),
      monthly_budget_usd: budget, calls_per_minute: rate, extraction_model_id: text(input.extraction_model_id),
    },
    errors,
  };
}

/** The steps of onboarding, in order. Each is done or not, with who and when; some need the tenant details first. */
export const STEPS = [
  { key: "call", label: "Fit call held", hint: "Their process, the sources it lives in, who owns the rules." },
  { key: "entity", label: "Our legal entity is registered", hint: "Nothing is signed before Rule Ledger exists as a company." },
  { key: "processing", label: "They accepted where AI runs", hint: "Claude and embeddings on Microsoft Foundry, US Data Zone: text is processed in the United States, with Anthropic and Microsoft as subprocessors. Named in the DPA." },
  { key: "agreement", label: "Terms and data processing addendum signed", hint: "Have both reviewed by a lawyer before the first signature." },
  { key: "tenant", label: "Tenant details complete", hint: "Microsoft tenant, first owner, workspace and model budget below.", needsTenant: true },
  { key: "deployed", label: "Deployment created with this tenant block", hint: "Paste the block into the deployment secret, then run the migration task." },
  { key: "consent", label: "Their Microsoft admin granted consent", hint: "Directory and sources, from the sign-in link in their deployment." },
  { key: "first_owner", label: "First owner signed in and set up a workspace", hint: "Topics, owners and a first source." },
] as const;
export type StepKey = (typeof STEPS)[number]["key"];
