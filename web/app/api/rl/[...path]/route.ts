/** Server-side proxy to the Ruleledger API: attaches the user's access token, which never reaches the browser. */
import { getToken } from "next-auth/jwt";
import { NextRequest, NextResponse } from "next/server";

import { devToken } from "@/lib/auth";
import { MAX_STREAM_UPLOAD, apiPath, bodyLimit, isOriginalDownload, isStreamUpload, query, sameOrigin, streamMetadataOk } from "@/lib/proxy";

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
  if (isStreamUpload(request.method, path)) return forwardStream(request, base, path, token);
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

/** A document's raw bytes (no base64): bounded while reading, forwarded with its integrity metadata. */
async function forwardStream(request: NextRequest, base: string, path: string, token: string) {
  const metadata = request.headers.get("x-ruleledger-upload-metadata");
  const declared = Number(request.headers.get("content-length") ?? "NaN");
  if ((request.headers.get("content-type") ?? "") !== "application/octet-stream" || !streamMetadataOk(metadata)) {
    return NextResponse.json({ detail: "Unsupported upload" }, { status: 415 });
  }
  if (!Number.isInteger(declared) || declared < 1 || declared > MAX_STREAM_UPLOAD || !request.body) {
    return NextResponse.json({ detail: "Request too large" }, { status: 413 });
  }
  const chunks: Uint8Array[] = [];
  let size = 0;
  const reader = request.body.getReader();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > declared) {
      await reader.cancel();
      return NextResponse.json({ detail: "Request too large" }, { status: 413 });
    }
    chunks.push(value);
  }
  const body = new Uint8Array(size);
  let at = 0;
  for (const c of chunks) { body.set(c, at); at += c.byteLength; }
  let upstream: Response;
  try {
    upstream = await fetch(base.replace(/\/+$/, "") + path, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, Accept: "application/json", "Content-Type": "application/octet-stream",
        "X-Ruleledger-Upload-Metadata": metadata!, "Content-Length": String(size) },
      body, cache: "no-store", redirect: "manual",
    });
  } catch {
    return NextResponse.json({ detail: "Ruleledger is unavailable" }, { status: 503 });
  }
  return new NextResponse(await upstream.text(), {
    status: upstream.status >= 300 && upstream.status < 400 ? 502 : upstream.status,
    headers: { "Content-Type": upstream.headers.get("content-type") ?? "application/json", "Cache-Control": "no-store" },
  });
}

export { forward as GET, forward as POST, forward as PUT };
