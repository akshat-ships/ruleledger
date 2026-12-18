import { cookies, headers } from "next/headers";

import { SESSION_COOKIE, SESSION_HOURS, addressTag, issueSession, operators, verifyPassword } from "@/lib/auth";
import { clientAddress } from "@/lib/console";
import { recordSignIn, signInBlocked } from "@/lib/store";

const DUMMY = "scrypt$16384$AAAAAAAAAAAAAAAAAAAAAA$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA";

export async function POST(req: Request) {
  const h = await headers();
  const origin = h.get("origin"), host = h.get("host");
  if (!origin || !host || new URL(origin).host !== host) return Response.json({ error: "Refused" }, { status: 403 });
  let body: { email?: unknown; password?: unknown };
  try { body = JSON.parse((await req.text()).slice(0, 2000)); } catch { return Response.json({ error: "Not JSON" }, { status: 400 }); }
  const email = typeof body.email === "string" ? body.email.trim().toLowerCase().slice(0, 254) : "";
  const attempt = body.password;
  const given = typeof attempt === "string" ? attempt.slice(0, 200) : "";
  const tag = addressTag(await clientAddress());
  if (await signInBlocked(email, tag)) {
    return Response.json({ error: "Too many failed attempts. Wait 15 minutes and try again." }, { status: 429 });
  }
  const stored = operators().get(email);
  // Always run one scrypt, so a wrong email takes as long as a wrong password.
  const ok = verifyPassword(given, stored ?? DUMMY) && stored !== undefined;
  await recordSignIn(email, tag, ok);
  if (!ok) return Response.json({ error: "That email and password don't match an operator." }, { status: 401 });
  (await cookies()).set(SESSION_COOKIE, issueSession(email), {
    httpOnly: true, secure: process.env.NODE_ENV === "production", sameSite: "strict", path: "/console", maxAge: SESSION_HOURS * 3600,
  });
  return Response.json({ ok: true });
}
