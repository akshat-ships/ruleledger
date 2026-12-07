/**
 * Rules for the server-side API proxy, kept pure so they can be tested:
 * only /v1/workspaces/<configured workspace>/... paths, no dot segments or encoded separators,
 * JSON bodies only, a bounded size, and same-origin requests for anything that changes state.
 */
export const MAX_BODY = 1_000_000;
/** A 16 MiB document (a scan, a long SOP) as base64 JSON; the API enforces the exact limit. Only this path gets it. */
export const MAX_BINARY_UPLOAD_BODY = 22_380_000;

export function bodyLimit(path: string): number {
  return /^\/v1\/workspaces\/[^/]+\/governance\/uploads\/binary$/.test(path) ? MAX_BINARY_UPLOAD_BODY : MAX_BODY;
}

/** Raw document uploads: the file's bytes as they are, with integrity metadata in one header. */
export const MAX_STREAM_UPLOAD = 16_777_216;

export function isStreamUpload(method: string, path: string): boolean {
  return method === "POST" && /^\/v1\/workspaces\/[^/]+\/governance\/uploads\/stream$/.test(path);
}

/** The metadata header the API validates (percent-encoded JSON); the proxy only bounds it. */
export function streamMetadataOk(value: string | null): boolean {
  return typeof value === "string" && value.length > 0 && value.length <= 8192 && /^[\x21-\x7e]+$/.test(value);
}

/** The only response the proxy passes through as bytes: a reviewer's copy of a quarantined original, always as a download. */
export function isOriginalDownload(method: string, path: string): boolean {
  return method === "GET" && /^\/v1\/workspaces\/[^/]+\/governance\/uploads\/[^/]+\/reviews\/[^/]+\/original$/.test(path);
}

export function apiPath(segments: string[], workspace: string): string | null {
  if (!segments.length || segments.length > 12) return null;
  for (const s of segments) {
    if (!s || s === "." || s === ".." || /[\\/%]/.test(s) || s.length > 512 || /[\u0000-\u001f\u007f]/.test(s)) return null;
  }
  // Organization administration (/v1/admin/...) is not tied to a workspace; the API checks the administrator itself.
  if (segments[0] === "v1" && segments[1] === "admin" && segments.length >= 3) return "/" + segments.map(encodeURIComponent).join("/");
  if (segments[0] !== "v1" || segments[1] !== "workspaces" || segments[2] !== workspace || segments.length < 4) return null;
  return "/" + segments.map(encodeURIComponent).join("/");
}

export function sameOrigin(method: string, origin: string | null, host: string | null): boolean {
  if (method === "GET" || method === "HEAD") return true;
  if (!origin || !host) return false;
  try {
    return new URL(origin).host === host;
  } catch {
    return false;
  }
}

export function query(search: string): string {
  const params = new URLSearchParams(search);
  const out = new URLSearchParams();
  for (const [key, value] of params) {
    if (/^[a-z_]{1,32}$/.test(key) && value.length <= 200) out.append(key, value);
  }
  const text = out.toString();
  return text ? `?${text}` : "";
}
