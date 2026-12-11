import { describe, expect, it } from "vitest";
import { CONNECT_PLATFORMS, connectCards } from "./connect";
import type { PlatformAccount } from "./data/types";

const acct = (p: Partial<PlatformAccount>): PlatformAccount => ({
  id: "1", provider: "tiktok", profileId: null, externalAccountId: "x", displayName: "X", state: "connected",
  scopes: [], expiresAt: null, hasToken: true, isDemo: false, ...p,
});

describe("connect cards", () => {
  it("one card per platform, official https URLs only", () => {
    expect(CONNECT_PLATFORMS.map((p) => p.provider)).toEqual(["tiktok", "instagram", "youtube", "meta_ads"]);
    for (const p of CONNECT_PLATFORMS) {
      for (const s of p.steps.filter((x) => x.url)) {
        expect(new URL(s.url!).protocol).toBe("https:");
        expect(new URL(s.url!).hostname).toMatch(/(^|\.)(tiktok\.com|facebook\.com|google\.com)$/);
      }
    }
  });

  it("not connected without rows, and says the token key is missing", () => {
    const cards = connectCards([], false);
    expect(cards.every((c) => c.state === "not_connected")).toBe(true);
    expect(cards[0].next).toContain("HOOKYARD_TOKEN_KEY");
    expect(connectCards([], true)[0].next).not.toContain("HOOKYARD_TOKEN_KEY");
  });

  it("the most urgent account state wins", () => {
    const cards = connectCards([acct({}), acct({ id: "2", state: "token_expired" }), acct({ id: "3", provider: "youtube", state: "needs_audit" })], true);
    expect(cards.map((c) => c.state)).toEqual(["token_expired", "not_connected", "needs_audit", "not_connected"]);
  });
});
