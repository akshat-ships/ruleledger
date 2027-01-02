import "server-only";

import postgres from "postgres";

import type { AccessRequest, StepKey, Tenant } from "./validate";
import { PRIVACY_VERSION, personalDomain } from "./validate";

// One pool per server instance. Neon (and any hosted Postgres) needs TLS; a local database doesn't.
const g = globalThis as unknown as { __siteSql?: ReturnType<typeof postgres> };
function db() {
  const url = process.env.DATABASE_URL;
  if (!url) throw new Error("DATABASE_URL is not set");
  g.__siteSql ??= postgres(url, { ssl: /@(localhost|127\.0\.0\.1)[:/]/.test(url) ? false : "require", max: 3, idle_timeout: 20,
    onnotice: () => {} });
  return g.__siteSql;
}

export const LIMITS = { perAddressPerHour: 5, perEmailPerDay: 1, signInFailures: 8, signInWindowMinutes: 15, declinedKeptDays: 180 };

export type Received = { outcome: "saved"; id: string } | { outcome: "repeat" | "busy" };

/** Saves a request. A repeat from the same address within a day, or a burst from one network, is not saved but looks
 *  the same to the sender (so the form can't be used to learn whether an address has asked before). */
export async function saveRequest(r: AccessRequest, addressTag: string): Promise<Received> {
  const sql = db();
  const [{ burst }] = await sql`SELECT count(*)::int AS burst FROM access_requests WHERE address_tag=${addressTag} AND created_at>now()-interval '1 hour'`;
  if (burst >= LIMITS.perAddressPerHour) return { outcome: "busy" };
  const [{ repeat }] = await sql`SELECT count(*)::int AS repeat FROM access_requests WHERE work_email=${r.work_email} AND created_at>now()-interval '1 day'`;
  if (repeat >= LIMITS.perEmailPerDay) return { outcome: "repeat" };
  const [{ id }] = await sql`INSERT INTO access_requests (name,work_email,company,role_title,company_size,team,suite,message,personal_email,privacy_version,address_tag)
    VALUES (${r.name},${r.work_email},${r.company},${r.role_title},${r.company_size},${r.team},${r.suite},${r.message},
            ${personalDomain(r.work_email)},${PRIVACY_VERSION},${addressTag}) RETURNING id`;
  return { outcome: "saved", id };
}

/* ------------------------------------------------------------------ console */

export async function signInBlocked(email: string, addressTag: string): Promise<boolean> {
  const [{ n }] = await db()`SELECT count(*)::int AS n FROM console_sign_in_failures
    WHERE (email=${email} OR address_tag=${addressTag}) AND at>now()-make_interval(mins=>${LIMITS.signInWindowMinutes})`;
  return n >= LIMITS.signInFailures;
}

export async function recordSignIn(email: string, addressTag: string, ok: boolean) {
  const sql = db();
  if (ok) {
    await sql`DELETE FROM console_sign_in_failures WHERE email=${email}`;
    await sql`INSERT INTO console_audit (operator,action) VALUES (${email},'signed_in')`;
  } else {
    await sql`INSERT INTO console_sign_in_failures (email,address_tag) VALUES (${email},${addressTag})`;
  }
}

export type RequestRow = AccessRequest & {
  id: string; created_at: string; personal_email: boolean; privacy_version: string; status: "new" | "approved" | "declined";
  decided_by: string | null; decided_at: string | null; decision_note: string | null;
};

/** Declined requests are kept for 180 days (the privacy notice says so), then deleted; this runs whenever the console lists. */
export async function listRequests(): Promise<RequestRow[]> {
  const sql = db();
  await sql`DELETE FROM access_requests WHERE status='declined' AND decided_at<now()-make_interval(days=>${LIMITS.declinedKeptDays})`;
  return (await sql`SELECT id,created_at,name,work_email,company,role_title,company_size,team,suite,message,personal_email,privacy_version,
    status,decided_by,decided_at,decision_note FROM access_requests ORDER BY (status='new') DESC, created_at DESC LIMIT 500`) as unknown as RequestRow[];
}

export async function getRequest(id: string): Promise<RequestRow | null> {
  if (!/^[0-9a-f-]{36}$/i.test(id)) return null;
  const [row] = await db()`SELECT id,created_at,name,work_email,company,role_title,company_size,team,suite,message,personal_email,privacy_version,
    status,decided_by,decided_at,decision_note FROM access_requests WHERE id=${id}`;
  return (row as unknown as RequestRow) ?? null;
}

export class Refused extends Error {}

/** Approve or decline a new request. A decision is final here; changing your mind means talking to them first. */
export async function decide(id: string, operator: string, approve: boolean, note: string) {
  const sql = db();
  await sql.begin(async (tx) => {
    const rows = await tx`UPDATE access_requests SET status=${approve ? "approved" : "declined"},decided_by=${operator},decided_at=now(),
      decision_note=${note || null} WHERE id=${id} AND status='new' RETURNING id`;
    if (!rows.length) throw new Refused("Already decided, or no such request.");
    if (approve) await tx`INSERT INTO onboarding (request_id,updated_by) VALUES (${id},${operator}) ON CONFLICT DO NOTHING`;
    await tx`INSERT INTO console_audit (operator,action,request_id,details) VALUES (${operator},${approve ? "approved" : "declined"},${id},
      ${tx.json({ note: note || null })})`;
  });
}

export type Step = { by: string; at: string; note: string | null };
export type Onboarding = { tenant: Partial<Record<keyof Tenant, string | number>>; steps: Partial<Record<StepKey, Step>>; updated_by: string; updated_at: string };

export async function getOnboarding(id: string): Promise<Onboarding | null> {
  const [row] = await db()`SELECT tenant,steps,updated_by,updated_at FROM onboarding WHERE request_id=${id}`;
  return (row as unknown as Onboarding) ?? null;
}

export async function saveTenant(id: string, operator: string, tenant: Partial<Record<keyof Tenant, string | number>>) {
  const sql = db();
  const rows = await sql`UPDATE onboarding SET tenant=${sql.json(tenant)},updated_by=${operator},updated_at=now() WHERE request_id=${id} RETURNING 1`;
  if (!rows.length) throw new Refused("Onboarding starts when a request is approved.");
  await sql`INSERT INTO console_audit (operator,action,request_id,details) VALUES (${operator},'tenant_saved',${id},${sql.json({ fields: Object.keys(tenant) })})`;
}

export async function setStep(id: string, operator: string, step: StepKey, done: boolean, note: string) {
  const sql = db();
  const value = { by: operator, at: new Date().toISOString(), note: note || null };
  const rows = done
    ? await sql`UPDATE onboarding SET steps=jsonb_set(steps,${[step]},${sql.json(value)}),updated_by=${operator},updated_at=now() WHERE request_id=${id} RETURNING 1`
    : await sql`UPDATE onboarding SET steps=steps-${step}::text,updated_by=${operator},updated_at=now() WHERE request_id=${id} RETURNING 1`;
  if (!rows.length) throw new Refused("Onboarding starts when a request is approved.");
  await sql`INSERT INTO console_audit (operator,action,request_id,details) VALUES (${operator},${done ? "step_done" : "step_undone"},${id},${sql.json({ step })})`;
}

export async function audit(id: string) {
  return (await db()`SELECT at,operator,action,details FROM console_audit WHERE request_id=${id} ORDER BY at DESC LIMIT 50`) as unknown as
    { at: string; operator: string; action: string; details: Record<string, unknown> }[];
}
