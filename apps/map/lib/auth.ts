/**
 * Owner gate: one passcode (HOOKYARD_OWNER_PASSCODE) and a signed session cookie.
 * Web Crypto only, so it runs in the proxy and in route handlers alike. The passcode is never logged or stored.
 *
 * Cookie value: "<expiry-ms>.<base64url HMAC-SHA256(expiry)>", keyed from the passcode, so changing the
 * passcode signs everyone out. The cookie is http-only (set by the login route).
 */

export const SESSION_COOKIE = "hk_session";
export const SESSION_TTL_MS = 7 * 24 * 3600 * 1000;

type Env = Record<string, string | undefined>;

/** The configured passcode, or undefined when the gate is off (unset or empty). */
export function getPasscode(env: Env = process.env): string | undefined {
  const v = env.HOOKYARD_OWNER_PASSCODE;
  return v && v.length > 0 ? v : undefined;
}

const enc = new TextEncoder();

async function hmac(key: string, message: string): Promise<Uint8Array> {
  const k = await crypto.subtle.importKey("raw", enc.encode(key), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return new Uint8Array(await crypto.subtle.sign("HMAC", k, enc.encode(message)));
}

/** Compares in time that does not depend on where the inputs differ (equal length by construction). */
export function timingSafeEqual(a: Uint8Array, b: Uint8Array): boolean {
  let diff = a.length ^ b.length;
  const n = Math.max(a.length, b.length);
  for (let i = 0; i < n; i++) diff |= (a[i] ?? 0) ^ (b[i] ?? 0);
  return diff === 0;
}

function b64url(bytes: Uint8Array): string {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** Constant-time passcode check: both sides are hashed to the same length first. */
export async function passcodeMatches(passcode: string, submitted: string): Promise<boolean> {
  const [a, b] = await Promise.all([hmac("hookyard-passcode-check", passcode), hmac("hookyard-passcode-check", submitted)]);
  return timingSafeEqual(a, b);
}

export async function signSession(passcode: string, now: number = Date.now(), ttlMs: number = SESSION_TTL_MS): Promise<string> {
  const exp = String(now + ttlMs);
  return `${exp}.${b64url(await hmac(`hookyard-session-v1|${passcode}`, exp))}`;
}

export async function verifySession(passcode: string, token: string | undefined, now: number = Date.now()): Promise<boolean> {
  if (!token) return false;
  const dot = token.indexOf(".");
  if (dot < 1) return false;
  const exp = token.slice(0, dot);
  if (!/^\d{10,16}$/.test(exp) || Number(exp) <= now) return false;
  const expected = b64url(await hmac(`hookyard-session-v1|${passcode}`, exp));
  return timingSafeEqual(enc.encode(expected), enc.encode(token.slice(dot + 1)));
}

/** Only same-site paths: blocks "//host" and "http://..." redirects after login. */
export function safeNext(next: string | null | undefined): string {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\") || next.startsWith("/login") || next.startsWith("/api/")) return "/";
  return next;
}
