/** Server-side proxy to the Ruleledger API: attaches the user's access token, which never reaches the browser. */
import { getToken } from "next-auth/jwt";
import { NextRequest, NextResponse } from "next/server";

import { devToken } from "@/lib/auth";
import { apiPath, bodyLimit, isOriginalDownload, query, sameOrigin } from "@/lib/proxy";

export const dynamic = "force-dynamic";

async function bearer(request: NextRequest): Promise<string | null> {
  const dev = devToken();
  if (dev) return dev;
  const token = await getToken({ req: request, secret: process.env.NEXTAUTH_SECRET });
  return typeof token?.accessToken === "string" && !token.error ? token.accessToken : null;
}

async function forward(request: NextRequest, { params }: { params: Promise<{ path: string[] }> }) {
  const base = process.env.RULELEDGER_API_URL;
  const workspace = process.env.RULELEDGER_WORKSPACE_ID ?? "";
  const path = apiPath((await params).path, workspace);
  if (!base || !path) return NextResponse.json({ detail: "Not found" }, { status: 404 });
  if (!sameOrigin(request.method, request.headers.get("origin"), request.headers.get("host"))) {
    return NextResponse.json({ detail: "Cross-site request refused" }, { status: 403 });
  }
  const token = await bearer(request);
  if (!token) return NextResponse.json({ detail: "Sign in required" }, { status: 401 });
  let body: string | undefined;
  if (request.method !== "GET") {
    if (!(request.headers.get("content-type") ?? "").startsWith("application/json")) {
      return NextResponse.json({ detail: "JSON required" }, { status: 415 });
    }
    body = await request.text();
    if (body.length > bodyLimit(path)) return NextResponse.json({ detail: "Request too large" }, { status: 413 });
  }
  let upstream: Response;
  try {
    upstream = await fetch(base.replace(/\/+$/, "") + path + query(request.nextUrl.search), {
      method: request.method,
      headers: { Authorization: `Bearer ${token}`, Accept: "application/json", ...(body !== undefined ? { "Content-Type": "application/json" } : {}) },
      body,
      cache: "no-store",
      redirect: "manual",
    });
  } catch {
    return NextResponse.json({ detail: "Ruleledger is unavailable" }, { status: 503 });
  }
  if (isOriginalDownload(request.method, path) && upstream.ok) {
    // Never rendered in this origin: a forced download, no sniffing, sandboxed if opened anyway.
    const disposition = /^attachment; filename="review-original\.[a-z]{2,5}"$/.test(upstream.headers.get("content-disposition") ?? "")
      ? upstream.headers.get("content-disposition")! : 'attachment; filename="review-original"';
    return new NextResponse(await upstream.arrayBuffer(), {
      status: 200,
      headers: { "Content-Type": "application/octet-stream", "Content-Disposition": disposition, "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox", "Cache-Control": "no-store" },
    });
  }
  const text = await upstream.text();
  return new NextResponse(text, {
    status: upstream.status >= 300 && upstream.status < 400 ? 502 : upstream.status,
    headers: { "Content-Type": upstream.headers.get("content-type") ?? "application/json", "Cache-Control": "no-store" },
  });
}

export { forward as GET, forward as POST, forward as PUT };
