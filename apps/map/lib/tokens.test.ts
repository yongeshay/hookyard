import { describe, expect, it } from "vitest";
import { decryptToken, encryptToken, sealedFromBytes, storePlatformToken, TokenKeyError, tokenKeyConfigured, type TokenBinding } from "./tokens";

// A throwaway key made for this test run only.
const KEY = Buffer.from(crypto.getRandomValues(new Uint8Array(32))).toString("base64");
const env = { HOOKYARD_TOKEN_KEY: KEY };
const acct: TokenBinding = { provider: "tiktok", profileId: "7", accountRef: "11" };

describe("platform token encryption", () => {
  it("round-trips, with a fresh IV every time", async () => {
    const a = await encryptToken("secret-token-value", acct, env);
    const b = await encryptToken("secret-token-value", acct, env);
    expect(a.ciphertext).toMatch(/^v1\.[A-Za-z0-9+/=]+\.[A-Za-z0-9+/=]+$/);
    expect(a.ciphertext).not.toContain("secret");
    expect(a.ciphertext).not.toBe(b.ciphertext);
    expect(a.keyVersion).toBe(1);
    expect(await decryptToken(a, acct, env)).toBe("secret-token-value");
  });

  it("is bound to the account it was sealed for", async () => {
    const a = await encryptToken("tok", acct, env);
    await expect(decryptToken(a, { ...acct, accountRef: "12" }, env)).rejects.toThrow(/could not be decrypted/);
    await expect(decryptToken(a, { ...acct, provider: "youtube" }, env)).rejects.toThrow();
  });

  it("detects tampering, a wrong key and a rotated key version", async () => {
    const a = await encryptToken("tok", acct, env);
    const parts = a.ciphertext.split(".");
    const ct = Buffer.from(parts[2], "base64");
    ct[0] ^= 1;
    await expect(decryptToken({ ...a, ciphertext: `${parts[0]}.${parts[1]}.${ct.toString("base64")}` }, acct, env)).rejects.toThrow();
    const other = { HOOKYARD_TOKEN_KEY: Buffer.from(crypto.getRandomValues(new Uint8Array(32))).toString("base64") };
    await expect(decryptToken(a, acct, other)).rejects.toThrow(/could not be decrypted/);
    await expect(decryptToken(a, acct, { ...env, HOOKYARD_TOKEN_KEY_VERSION: "2" })).rejects.toBeInstanceOf(TokenKeyError);
    const v2 = await encryptToken("tok", acct, { ...env, HOOKYARD_TOKEN_KEY_VERSION: "2" });
    expect(v2.keyVersion).toBe(2);
  });

  it("refuses without a usable key, and stores nothing", async () => {
    expect(tokenKeyConfigured({})).toBe(false);
    expect(tokenKeyConfigured(env)).toBe(true);
    await expect(encryptToken("tok", acct, {})).rejects.toBeInstanceOf(TokenKeyError);
    await expect(encryptToken("tok", acct, { HOOKYARD_TOKEN_KEY: "c2hvcnQ=" })).rejects.toBeInstanceOf(TokenKeyError);
    await expect(encryptToken("tok", acct, { HOOKYARD_TOKEN_KEY: "not base64 !!" })).rejects.toBeInstanceOf(TokenKeyError);
    let calls = 0;
    const sql = async () => {
      calls++;
      return [];
    };
    const input = { ...acct, scopes: ["video.publish"], accessToken: "tok", expiresAt: null };
    await expect(storePlatformToken(sql, input, {})).rejects.toBeInstanceOf(TokenKeyError);
    expect(calls).toBe(0);
  });

  it("stores only ciphertext and the key version", async () => {
    const seen: unknown[][] = [];
    const sql = async (_s: TemplateStringsArray, ...values: unknown[]) => {
      seen.push(values);
      return [];
    };
    await storePlatformToken(sql, { ...acct, scopes: ["video.publish"], accessToken: "plain-token", refreshToken: "plain-refresh", expiresAt: null }, env);
    expect(seen).toHaveLength(1);
    const text = seen[0].map((v) => (Buffer.isBuffer(v) ? v.toString("utf8") : JSON.stringify(v))).join(" ");
    expect(text).not.toContain("plain-token");
    expect(text).not.toContain("plain-refresh");
    const bytes = seen[0].filter((v) => Buffer.isBuffer(v)) as Buffer[];
    expect(bytes).toHaveLength(2);
    expect(await decryptToken(sealedFromBytes(bytes[0], 1), acct, env)).toBe("plain-token");
    expect(await decryptToken(sealedFromBytes(bytes[1], 1), acct, env)).toBe("plain-refresh");
    expect(seen[0]).toContain(1); // key version stored
  });
});
