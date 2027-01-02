import { headers } from "next/headers";
import { after } from "next/server";

import { addressTag } from "@/lib/auth";
import { pingOperators } from "@/lib/notify";
import { saveRequest } from "@/lib/store";
import { checkRequest } from "@/lib/validate";

/** The request-access form. Same-origin JSON only; a filled honeypot or a burst is accepted silently and not saved. */
export async function POST(req: Request) {
  const h = await headers();
  const origin = h.get("origin"), host = h.get("host");
  if (!origin || !host || new URL(origin).host !== host) return Response.json({ error: "Refused" }, { status: 403 });
  if (!(h.get("content-type") ?? "").startsWith("application/json")) return Response.json({ error: "Send JSON" }, { status: 415 });
  const raw = await req.text();
  if (raw.length > 8000) return Response.json({ error: "Too long" }, { status: 413 });
  let body: Record<string, unknown>;
  try { body = JSON.parse(raw); } catch { return Response.json({ error: "Not JSON" }, { status: 400 }); }
  if (typeof body !== "object" || body === null || Array.isArray(body)) return Response.json({ error: "Not an object" }, { status: 400 });
  if (typeof body.website === "string" && body.website !== "") return Response.json({ received: true });  // honeypot: bots fill every field
  const checked = checkRequest(body);
  if (!checked.ok) return Response.json({ errors: checked.errors }, { status: 422 });
  const ip = (h.get("x-forwarded-for") ?? "").split(",")[0].trim() || h.get("x-real-ip") || "unknown";
  try {
    const saved = await saveRequest(checked.value, addressTag(ip));
    // Only a new request, never a repeat; after the reply, so how long it takes doesn't tell the sender which it was.
    if (saved.outcome === "saved") after(() => pingOperators(checked.value, saved.id));
    if (saved.outcome === "busy") return Response.json({ error: "Too many requests from your network. Try again in an hour." }, { status: 429 });
    return Response.json({ received: true });
  } catch (e) {
    console.error("access request not saved", e instanceof Error ? e.message : e);
    return Response.json({ error: "We couldn't save that. Please try again in a few minutes." }, { status: 503 });
  }
}
