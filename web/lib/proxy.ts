/**
 * Rules for the server-side API proxy, kept pure so they can be tested:
 * only /v1/workspaces/<configured workspace>/... paths, no dot segments or encoded separators,
 * JSON bodies only, a bounded size, and same-origin requests for anything that changes state.
 */
export const MAX_BODY = 1_000_000;

export function apiPath(segments: string[], workspace: string): string | null {
  if (!segments.length || segments.length > 12) return null;
  for (const s of segments) {
    if (!s || s === "." || s === ".." || /[\\/%]/.test(s) || s.length > 512 || /[\u0000-\u001f\u007f]/.test(s)) return null;
  }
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
