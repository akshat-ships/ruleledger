/**
 * Operator sign-in for the console. Operators are listed in CONSOLE_OPERATORS as `email=scrypt$...` pairs separated
 * by commas; the hash comes from `npm run make-operator`, which reads the password from a hidden prompt, so no
 * password is ever typed into a file, a chat or a terminal history. A session is a signed cookie that names the
 * operator and its expiry; it stops working when the operator is removed from the list or SESSION_SECRET changes.
 */
import { createHmac, randomBytes, scryptSync, timingSafeEqual } from "node:crypto";

export const SESSION_COOKIE = "rl_console";
export const SESSION_HOURS = 12;
const N = 16384, R = 8, P = 1, KEYLEN = 32;

const b64url = (b: Buffer) => b.toString("base64url");

export function hashPassword(password: string, salt = randomBytes(16)): string {
  if (password.length < 12) throw new Error("Use at least 12 characters.");
  return `scrypt$${N}$${b64url(salt)}$${b64url(scryptSync(password, salt, KEYLEN, { N, r: R, p: P }))}`;
}

export function verifyPassword(password: string, stored: string): boolean {
  const [scheme, n, salt, hash] = stored.split("$");
  if (scheme !== "scrypt" || Number(n) !== N || !salt || !hash) return false;
  const expected = Buffer.from(hash, "base64url");
  const actual = scryptSync(password, Buffer.from(salt, "base64url"), expected.length, { N, r: R, p: P });
  return actual.length === expected.length && timingSafeEqual(actual, expected);
}

/** email -> hash, from `a@x.com=scrypt$...,b@y.com=scrypt$...`. Malformed entries are ignored. */
export function operators(env = process.env.CONSOLE_OPERATORS ?? ""): Map<string, string> {
  const out = new Map<string, string>();
  for (const entry of env.split(",")) {
    const at = entry.indexOf("=");
    const email = entry.slice(0, at).trim().toLowerCase(), hash = entry.slice(at + 1).trim();
    if (at > 0 && email.includes("@") && hash.startsWith("scrypt$")) out.set(email, hash);
  }
  return out;
}

function secret(value = process.env.SESSION_SECRET ?? ""): Buffer {
  if (value.length < 32) throw new Error("SESSION_SECRET must be at least 32 characters.");
  return Buffer.from(value);
}

const sign = (payload: string, key: Buffer) => b64url(createHmac("sha256", key).update(payload).digest());

export function issueSession(email: string, now = Date.now(), key = secret()): string {
  const payload = `${b64url(Buffer.from(email.toLowerCase()))}.${now + SESSION_HOURS * 3600_000}`;
  return `${payload}.${sign(payload, key)}`;
}

/** The operator's email if the cookie is genuine, unexpired and its operator is still listed; otherwise null. */
export function readSession(cookie: string | undefined, now = Date.now(), key?: Buffer, listed = operators()): string | null {
  if (!cookie) return null;
  const parts = cookie.split(".");
  if (parts.length !== 3) return null;
  let k: Buffer;
  try { k = key ?? secret(); } catch { return null; }
  const expected = Buffer.from(sign(`${parts[0]}.${parts[1]}`, k)), given = Buffer.from(parts[2]);
  if (expected.length !== given.length || !timingSafeEqual(expected, given)) return null;
  if (!(Number(parts[1]) > now)) return null;
  const email = Buffer.from(parts[0], "base64url").toString();
  return listed.has(email) ? email : null;
}

/** A stable, non-reversible tag for an address, for rate limits; never stored as the address itself. */
export function addressTag(ip: string, key = process.env.SESSION_SECRET ?? "local"): string {
  return createHmac("sha256", key).update(`ip:${ip}`).digest("hex").slice(0, 32);
}
