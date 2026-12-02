/** Browser-side calls go to this app's own proxy (/api/rl/...), never to the API directly. */
export const WORKSPACE = process.env.NEXT_PUBLIC_WORKSPACE_ID ?? "ap";

export class ApiError extends Error {
  constructor(public status: number) {
    super(
      status === 401
        ? "Please sign in again."
        : status === 404
          ? "This isn't available to you, or it no longer exists."
          : status === 409
            ? "Someone else just changed this. Refresh and try again."
            : status === 422
              ? "That request wasn't valid."
              : status === 429
                ? "Too many requests in progress. Try again shortly."
                : "Ruleledger is unavailable right now.",
    );
  }
}

export async function api<T>(path: string, init?: { method?: "GET" | "POST" | "PUT"; body?: unknown }): Promise<T> {
  const response = await fetch(`/api/rl/v1/workspaces/${encodeURIComponent(WORKSPACE)}${path}`, {
    method: init?.method ?? "GET",
    headers: init?.body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: init?.body !== undefined ? JSON.stringify(init.body) : undefined,
    cache: "no-store",
  });
  if (!response.ok) throw new ApiError(response.status);
  return (await response.json()) as T;
}

export function requestKey(): string {
  return crypto.randomUUID().replace(/-/g, "");
}
