/** Browser-side calls go to this app's own proxy (/api/rl/...), never to the API directly. */
export const WORKSPACE = process.env.NEXT_PUBLIC_WORKSPACE_ID ?? "ap";

export class ApiError extends Error {
  /** `detail`: the API's own explanation, used for conflicts (409), which the API words for people (an approval step, an edited change). */
  /** `detail`: the API's own wording, kept for screens that show a fixed, people-worded reason (e.g. a failed sync). */
  public detail?: string;
  constructor(public status: number, detail?: string) {
    super(
      status === 409 && detail
        ? detail
        : status === 401
        ? "Please sign in again."
        : status === 404
          ? "This isn't available to you, or it no longer exists."
          : status === 409
            ? "Someone else just changed this. Refresh and try again."
            : status === 413
              ? "That file is too large."
              : status === 415
                ? "That kind of file isn't supported."
                : status === 422
              ? "That request wasn't valid."
              : status === 429
                ? "Too many requests in progress. Try again shortly."
                : "Ruleledger is unavailable right now.",
    );
    this.detail = detail;
  }
}

export async function api<T>(path: string, init?: { method?: "GET" | "POST" | "PUT"; body?: unknown }): Promise<T> {
  const response = await fetch(`/api/rl/v1/workspaces/${encodeURIComponent(WORKSPACE)}${path}`, {
    method: init?.method ?? "GET",
    headers: init?.body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: init?.body !== undefined ? JSON.stringify(init.body) : undefined,
    cache: "no-store",
  });
  if (response.status === 401) signInAgain();
  if (!response.ok) throw new ApiError(response.status, await conflictDetail(response));
  return (await response.json()) as T;
}

/** A document's bytes as they are (no base64), with its size and SHA-256 so the API can check nothing was altered. */
export async function uploadDocument<T>(file: File, meta: { title: string; media_type: string; request_key: string; authorized: true }): Promise<T> {
  const bytes = await file.arrayBuffer();
  const digest = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)), (b) => b.toString(16).padStart(2, "0")).join("");
  const header = encodeURIComponent(JSON.stringify({ ...meta, size_bytes: bytes.byteLength, content_sha256: digest }));
  const response = await fetch(`/api/rl/v1/workspaces/${encodeURIComponent(WORKSPACE)}/governance/uploads/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/octet-stream", "X-Ruleledger-Upload-Metadata": header },
    body: bytes,
    cache: "no-store",
  });
  if (response.status === 401) signInAgain();
  if (!response.ok) throw new ApiError(response.status, await conflictDetail(response));
  return (await response.json()) as T;
}

/** Organization administration lives outside any workspace: /api/rl/v1/admin/... */
export async function adminApi<T>(path: string, init?: { method?: "GET" | "POST" | "PUT"; body?: unknown }): Promise<T> {
  const response = await fetch(`/api/rl/v1/admin${path}`, {
    method: init?.method ?? "GET",
    headers: init?.body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: init?.body !== undefined ? JSON.stringify(init.body) : undefined,
    cache: "no-store",
  });
  if (response.status === 401) signInAgain();
  if (!response.ok) throw new ApiError(response.status, await conflictDetail(response, response.status === 502));
  return (await response.json()) as T;
}

/** The API's explanation of a conflict (409). Admin screens also take a 502's: the directory sync words Microsoft's refusals for people. */
export async function conflictDetail(response: Response, upstreamRefusal = false): Promise<string | undefined> {
  if (response.status !== 409 && !upstreamRefusal) return undefined;
  try {
    const body = (await response.json()) as { detail?: unknown };
    return typeof body.detail === "string" && body.detail.length <= 300 ? body.detail : undefined;
  } catch {
    return undefined;
  }
}

let redirecting = false;

/** The session expired or could not be refreshed: sign in again, then come back to the same page. */
function signInAgain() {
  if (redirecting || typeof window === "undefined") return;
  redirecting = true;
  const back = window.location.pathname + window.location.search;
  // A full page load is intended, so no stale data from the expired session stays on screen.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.assign(`/signin?callbackUrl=${encodeURIComponent(back)}`);
}

/** Saves a file the API returns as a download (the proxy only allows this for quarantined originals). */
export async function download(path: string, filename: string): Promise<void> {
  const response = await fetch(`/api/rl/v1/workspaces/${encodeURIComponent(WORKSPACE)}${path}`, { cache: "no-store" });
  if (!response.ok) throw new ApiError(response.status);
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function requestKey(): string {
  return crypto.randomUUID().replace(/-/g, "");
}
