/**
 * A ping for operators when a new access request arrives (M58), so nobody has to keep the console open.
 *
 * Optional: set NEW_REQUEST_WEBHOOK_URL to an incoming-webhook address that takes `{"text": "..."}` (Slack and Google
 * Chat do; so does a Teams Workflows flow set to read that field). The message names the company, its size and
 * suite, and links to the console. It never carries the person's name, email or message: those stay behind the
 * console's sign-in. A failed ping is logged and never stops the request from being saved.
 */

export type Ping = { company: string; company_size: string; suite: string };

const LOCAL = new Set(["127.0.0.1", "localhost", "[::1]"]);

/** The webhook address if it is usable: HTTPS, or plain HTTP to this machine for local testing. */
export function webhookUrl(raw: string | undefined): URL | null {
  if (!raw) return null;
  try {
    const url = new URL(raw);
    if (url.username || url.password) return null;
    if (url.protocol === "https:" || (url.protocol === "http:" && LOCAL.has(url.hostname))) return url;
  } catch { /* not a URL */ }
  return null;
}

export function pingText(r: Ping, id: string, siteUrl: string): string {
  const clean = (s: string) => s.replace(/[\u0000-\u001f\u007f<>*_`~|[\]]/g, " ").replace(/\s+/g, " ").trim().slice(0, 120);
  const link = `${siteUrl.replace(/\/+$/, "")}/console/requests/${encodeURIComponent(id)}`;
  return `New access request: ${clean(r.company)} (${clean(r.company_size)} people, ${clean(r.suite)}). Open the console: ${link}`;
}

export async function pingOperators(r: Ping, id: string): Promise<boolean> {
  const url = webhookUrl(process.env.NEW_REQUEST_WEBHOOK_URL);
  if (!url) return false;
  try {
    const res = await fetch(url, {
      method: "POST", headers: { "content-type": "application/json" }, redirect: "error", signal: AbortSignal.timeout(3000),
      body: JSON.stringify({ text: pingText(r, id, process.env.SITE_URL ?? "https://nekora.app") }),
    });
    if (!res.ok) console.error("operator ping refused", res.status);
    return res.ok;
  } catch (e) {
    console.error("operator ping failed", e instanceof Error ? e.name : "error");
    return false;
  }
}
