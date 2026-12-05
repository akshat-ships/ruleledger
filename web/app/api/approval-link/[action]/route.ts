/**
 * Public proxy for client approvers, who have no account: the single-change link is their only credential.
 * Only two fixed API calls, POST with a small JSON body, same origin. No user token is attached, and the
 * approval token is in the body (it reached this page in the URL fragment, which browsers never send).
 */
import { NextRequest, NextResponse } from "next/server";

import { sameOrigin } from "@/lib/proxy";

export const dynamic = "force-dynamic";
const ACTIONS = new Set(["preview", "decision"]);
const MAX = 4_000;

export async function POST(request: NextRequest, { params }: { params: Promise<{ action: string }> }) {
  const { action } = await params;
  const base = process.env.RULELEDGER_API_URL;
  if (!base || !ACTIONS.has(action)) return NextResponse.json({ detail: "Not found" }, { status: 404 });
  if (!sameOrigin("POST", request.headers.get("origin"), request.headers.get("host"))) {
    return NextResponse.json({ detail: "Cross-site request refused" }, { status: 403 });
  }
  if (!(request.headers.get("content-type") ?? "").startsWith("application/json")) {
    return NextResponse.json({ detail: "JSON required" }, { status: 415 });
  }
  const body = await request.text();
  if (body.length > MAX) return NextResponse.json({ detail: "Request too large" }, { status: 413 });
  let upstream: Response;
  try {
    upstream = await fetch(`${base.replace(/\/+$/, "")}/v1/approval-links/${action}`, {
      method: "POST",
      headers: { Accept: "application/json", "Content-Type": "application/json" },
      body,
      cache: "no-store",
      redirect: "manual",
    });
  } catch {
    return NextResponse.json({ detail: "Ruleledger is unavailable" }, { status: 503 });
  }
  return new NextResponse(await upstream.text(), {
    status: upstream.status >= 300 && upstream.status < 400 ? 502 : upstream.status,
    headers: { "Content-Type": "application/json", "Cache-Control": "no-store", "Referrer-Policy": "no-referrer" },
  });
}
