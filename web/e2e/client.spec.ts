import { expect, test } from "@playwright/test";

import { ApiError, WORKSPACE, adminApi, api, errorText } from "../lib/client";
import { roleName } from "../lib/format";

/* What people read when a request fails, and what is sent: no browser needed. */

const TEXT: Record<number, string> = {
  401: "Please sign in again.",
  404: "This isn't available to you, or it no longer exists.",
  409: "Someone else just changed this. Refresh and try again.",
  413: "That file is too large.",
  415: "That kind of file isn't supported.",
  422: "That request wasn't valid.",
  429: "Too many requests in progress. Try again shortly.",
  403: "Ruleledger is unavailable right now.",
  500: "Ruleledger is unavailable right now.",
  503: "Ruleledger is unavailable right now.",
};

test("each refusal has fixed wording; only a conflict shows the API's own", () => {
  for (const [status, text] of Object.entries(TEXT)) {
    expect(new ApiError(Number(status)).message).toBe(text);
    const explained = new ApiError(Number(status), "Step 2 is waiting");
    expect(explained.message).toBe(status === "409" ? "Step 2 is waiting" : text);
    expect(explained.detail).toBe("Step 2 is waiting");
    expect(explained.status).toBe(Number(status));
  }
  expect(new ApiError(409, "").message).toBe(TEXT[409]);
});

test("anything but an API refusal uses the screen's own words", () => {
  expect(errorText(new ApiError(429), "Could not save.")).toBe(TEXT[429]);
  expect(errorText(new TypeError("Failed to fetch"), "Could not save.")).toBe("Could not save.");
  expect(errorText(undefined, "Could not save.")).toBe("Could not save.");
});

test("workspace and administration calls send the same request to their own paths", async () => {
  const real = globalThis.fetch;
  const calls: [string, RequestInit][] = [];
  let reply = () => Response.json({ ok: true });
  globalThis.fetch = (async (url: string, init: RequestInit) => { calls.push([url, init]); return reply(); }) as typeof fetch;
  try {
    for (const [call, base] of [[api, `/api/rl/v1/workspaces/${WORKSPACE}`], [adminApi, "/api/rl/v1/admin"]] as const) {
      calls.length = 0;
      reply = () => Response.json({ ok: true });
      expect(await call("/things")).toEqual({ ok: true });
      await call("/things", { method: "PUT", body: { a: 1 } });
      await call("/things", { method: "POST" });
      expect(calls).toEqual([
        [`${base}/things`, { method: "GET", headers: undefined, body: undefined, cache: "no-store" }],
        [`${base}/things`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: '{"a":1}', cache: "no-store" }],
        [`${base}/things`, { method: "POST", headers: undefined, body: undefined, cache: "no-store" }],
      ]);
      reply = () => Response.json({ detail: "Worded for people" }, { status: 409 });
      await expect(call("/things")).rejects.toMatchObject({ status: 409, message: "Worded for people" });
      // A failed directory sync explains itself to administrators only.
      reply = () => Response.json({ detail: "Microsoft refused" }, { status: 502 });
      await expect(call("/things")).rejects.toMatchObject({ status: 502, detail: call === adminApi ? "Microsoft refused" : undefined });
    }
  } finally {
    globalThis.fetch = real;
  }
});

test("roles are named the same everywhere", () => {
  expect(["employee", "reviewer", "owner", "auditor"].map(roleName)).toEqual(["Team member", "Reviewer", "Process owner", "auditor"]);
});
