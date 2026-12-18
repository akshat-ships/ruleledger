import "server-only";

import { cookies, headers } from "next/headers";

import { SESSION_COOKIE, readSession } from "./auth";

/** The signed-in operator's email, or null. */
export async function operator(): Promise<string | null> {
  return readSession((await cookies()).get(SESSION_COOKIE)?.value);
}

/** For console API routes: same-origin JSON from a signed-in operator, or the Response to send back instead. */
export async function guard(req: Request): Promise<{ who: string; body: Record<string, unknown> } | Response> {
  const h = await headers();
  const origin = h.get("origin"), host = h.get("host");
  if (!origin || !host || new URL(origin).host !== host) return Response.json({ error: "Refused" }, { status: 403 });
  const who = await operator();
  if (!who) return Response.json({ error: "Sign in again." }, { status: 401 });
  if (!(h.get("content-type") ?? "").startsWith("application/json")) return Response.json({ error: "Send JSON" }, { status: 415 });
  const raw = await req.text();
  if (raw.length > 20000) return Response.json({ error: "Too long" }, { status: 413 });
  try {
    const body = JSON.parse(raw);
    if (typeof body !== "object" || body === null || Array.isArray(body)) throw new Error();
    return { who, body };
  } catch {
    return Response.json({ error: "Not JSON" }, { status: 400 });
  }
}

export async function clientAddress(): Promise<string> {
  const h = await headers();
  return (h.get("x-forwarded-for") ?? "").split(",")[0].trim() || h.get("x-real-ip") || "unknown";
}
