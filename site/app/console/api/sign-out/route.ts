import { cookies, headers } from "next/headers";

import { SESSION_COOKIE } from "@/lib/auth";

export async function POST() {
  const h = await headers();
  const origin = h.get("origin"), host = h.get("host");
  if (!origin || !host || new URL(origin).host !== host) return Response.json({ error: "Refused" }, { status: 403 });
  (await cookies()).delete({ name: SESSION_COOKIE, path: "/console" });
  return Response.json({ ok: true });
}
