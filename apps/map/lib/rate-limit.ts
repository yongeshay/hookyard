/**
 * Best-effort login throttle, per client, with exponential backoff and NO global lockout: one person's bad guesses
 * can never lock the owner out from another address.
 *
 * Limits of in-memory throttling on serverless hosting (also in README.md): state lives in the memory of one
 * server instance. Vercel runs several instances and recycles them, so each starts with an empty table; an attacker
 * who spreads guesses across instances, or waits for a cold start, gets more tries than shown here. This slows
 * guessing, it is not a hard guarantee: the real defences are a long random passcode and the constant-time compare.
 */
export interface Limiter {
  /** Returns seconds to wait if the key must back off, else 0. */
  blocked(key: string, now?: number): number;
  fail(key: string, now?: number): void;
  succeed(key: string): void;
}

export interface LimiterOptions {
  /** Failures allowed with no delay (default 3). */
  free?: number;
  /** First delay after the free tries, in ms; doubles with every further failure (default 5 s). */
  baseMs?: number;
  /** Longest delay (default 15 minutes). */
  maxMs?: number;
  /** A client's failures are forgotten after this long without a failure (default 1 hour). */
  forgetMs?: number;
  /** Most clients kept in memory; the oldest are dropped first (default 5000). */
  maxKeys?: number;
}

/** Delay after `failures` bad tries: 0 for the free tries, then baseMs, 2x, 4x ... up to maxMs. */
export function backoffMs(failures: number, free = 3, baseMs = 5000, maxMs = 15 * 60_000): number {
  if (failures <= free) return 0;
  return Math.min(maxMs, baseMs * 2 ** (failures - free - 1));
}

export function createLimiter(opts: LimiterOptions = {}): Limiter {
  const free = opts.free ?? 3;
  const baseMs = opts.baseMs ?? 5000;
  const maxMs = opts.maxMs ?? 15 * 60_000;
  const forgetMs = opts.forgetMs ?? 60 * 60_000;
  const maxKeys = opts.maxKeys ?? 5000;
  const byKey = new Map<string, { fails: number; last: number }>();
  return {
    blocked(key, now = Date.now()) {
      const e = byKey.get(key);
      if (!e) return 0;
      if (now - e.last > forgetMs) {
        byKey.delete(key);
        return 0;
      }
      const wait = backoffMs(e.fails, free, baseMs, maxMs) - (now - e.last);
      return wait > 0 ? Math.ceil(wait / 1000) : 0;
    },
    fail(key, now = Date.now()) {
      const e = byKey.get(key);
      const fails = e && now - e.last <= forgetMs ? e.fails + 1 : 1;
      byKey.delete(key); // re-insert so the oldest clients come first when trimming
      byKey.set(key, { fails, last: now });
      while (byKey.size > maxKeys) byKey.delete(byKey.keys().next().value as string);
    },
    succeed(key) {
      byKey.delete(key);
    },
  };
}

export const loginLimiter = createLimiter();

/** First address of a comma-separated header, if it looks like an IP address. */
function firstIp(v: string | null): string | null {
  const first = (v ?? "").split(",")[0].trim();
  return /^[0-9a-fA-F:.]{3,45}$/.test(first) ? first : null;
}

async function shortHash(text: string): Promise<string> {
  const d = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text)));
  return Array.from(d.slice(0, 8), (b) => b.toString(16).padStart(2, "0")).join("");
}

/**
 * The key to throttle a login attempt by. On Vercel the platform sets x-vercel-forwarded-for (and overwrites
 * x-forwarded-for and x-real-ip), so those carry the real client address. Elsewhere x-forwarded-for can be
 * invented by the client, which only lets an attacker pick a fresh key for themselves; it still cannot lock
 * anyone else out. Without any address the key falls back to a hash of the browser's headers, so people with
 * different browsers do not share a bucket.
 */
export async function clientKey(headers: Pick<Headers, "get">): Promise<string> {
  const ip = firstIp(headers.get("x-vercel-forwarded-for")) ?? firstIp(headers.get("x-real-ip")) ?? firstIp(headers.get("x-forwarded-for"));
  if (ip) return `ip:${ip}`;
  const fp = `${headers.get("user-agent") ?? ""}|${headers.get("accept-language") ?? ""}`;
  return `ua:${await shortHash(fp)}`;
}
