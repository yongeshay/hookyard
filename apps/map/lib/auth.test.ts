import { describe, expect, it } from "vitest";
import { getPasscode, passcodeMatches, safeNext, signSession, timingSafeEqual, verifySession } from "./auth";
import { backoffMs, clientKey, createLimiter } from "./rate-limit";

describe("owner gate", () => {
  it("treats an unset or empty passcode as no gate", () => {
    expect(getPasscode({})).toBeUndefined();
    expect(getPasscode({ HOOKYARD_OWNER_PASSCODE: "" })).toBeUndefined();
    expect(getPasscode({ HOOKYARD_OWNER_PASSCODE: "abc" })).toBe("abc");
  });

  it("compares passcodes without leaking length or position", async () => {
    expect(await passcodeMatches("correct horse", "correct horse")).toBe(true);
    expect(await passcodeMatches("correct horse", "correct horsE")).toBe(false);
    expect(await passcodeMatches("correct horse", "")).toBe(false);
    expect(await passcodeMatches("correct horse", "correct horse and more")).toBe(false);
    expect(timingSafeEqual(new Uint8Array([1, 2]), new Uint8Array([1, 2]))).toBe(true);
    expect(timingSafeEqual(new Uint8Array([1, 2]), new Uint8Array([1, 2, 0]))).toBe(false);
  });

  it("signs sessions that expire and die with the passcode", async () => {
    const now = 1_800_000_000_000;
    const token = await signSession("pass-1", now, 1000);
    expect(await verifySession("pass-1", token, now + 500)).toBe(true);
    expect(await verifySession("pass-1", token, now + 1001)).toBe(false);
    expect(await verifySession("pass-2", token, now + 500)).toBe(false);
    expect(await verifySession("pass-1", undefined, now)).toBe(false);
    expect(await verifySession("pass-1", "garbage", now)).toBe(false);
    const [exp, sig] = token.split(".");
    expect(await verifySession("pass-1", `${Number(exp) + 99999}.${sig}`, now)).toBe(false);
    expect(token).not.toContain("pass-1");
  });

  it("only follows same-site next paths", () => {
    expect(safeNext("/approve")).toBe("/approve");
    expect(safeNext("//evil.example")).toBe("/");
    expect(safeNext("https://evil.example")).toBe("/");
    expect(safeNext("/api/logout")).toBe("/");
    expect(safeNext(null)).toBe("/");
  });
});

describe("login rate limit", () => {
  it("backs off exponentially per client after the free tries, and caps the delay", () => {
    expect([1, 2, 3, 4, 5, 6, 7].map((n) => backoffMs(n))).toEqual([0, 0, 0, 5000, 10000, 20000, 40000]);
    expect(backoffMs(40)).toBe(15 * 60_000);
  });

  it("blocks only the client that failed, and frees it after the delay or on success", () => {
    const l = createLimiter();
    for (let i = 0; i < 3; i++) {
      expect(l.blocked("ip:a", 1000 + i)).toBe(0);
      l.fail("ip:a", 1000 + i);
    }
    expect(l.blocked("ip:a", 1100)).toBe(0); // three free tries
    l.fail("ip:a", 1100);
    expect(l.blocked("ip:a", 1200)).toBeGreaterThan(0);
    expect(l.blocked("ip:b", 1200)).toBe(0);
    expect(l.blocked("ip:a", 1100 + 5001)).toBe(0);
    l.succeed("ip:a");
    expect(l.blocked("ip:a", 1101)).toBe(0);
  });

  it("has no global lockout: many clients failing never blocks a new one", () => {
    const l = createLimiter();
    for (let i = 0; i < 500; i++) for (let k = 0; k < 10; k++) l.fail(`ip:${i}`, 1000 + k);
    expect(l.blocked("ip:owner", 2000)).toBe(0);
  });

  it("forgets old failures and bounds its memory", () => {
    const l = createLimiter({ forgetMs: 1000, maxKeys: 3 });
    for (let k = 0; k < 6; k++) l.fail("x", 10 + k);
    expect(l.blocked("x", 50)).toBeGreaterThan(0);
    expect(l.blocked("x", 5000)).toBe(0);
    for (const k of ["a", "b", "c", "d"]) for (let n = 0; n < 6; n++) l.fail(k, 100);
    expect(l.blocked("a", 101)).toBe(0); // dropped as the oldest
    expect(l.blocked("d", 101)).toBeGreaterThan(0);
  });

  it("keys by the address Vercel reports, then real-ip, then forwarded-for, then a browser hash", async () => {
    const h = (o: Record<string, string>) => ({ get: (k: string) => o[k.toLowerCase()] ?? null });
    expect(await clientKey(h({ "x-vercel-forwarded-for": "203.0.113.9, 10.0.0.1", "x-forwarded-for": "1.1.1.1" }))).toBe("ip:203.0.113.9");
    expect(await clientKey(h({ "x-real-ip": "198.51.100.2" }))).toBe("ip:198.51.100.2");
    expect(await clientKey(h({ "x-forwarded-for": "2001:db8::1" }))).toBe("ip:2001:db8::1");
    expect(await clientKey(h({ "x-forwarded-for": "<script>" }))).toMatch(/^ua:[0-9a-f]{16}$/);
    const a = await clientKey(h({ "user-agent": "A" }));
    expect(a).not.toBe(await clientKey(h({ "user-agent": "B" })));
  });
});
