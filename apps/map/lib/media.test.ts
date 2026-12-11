import { describe, expect, it } from "vitest";
import { firstSafeMediaUrl, parseGates, safeMediaUrl } from "./media";

describe("media URL sanitising", () => {
  it("accepts plain http and https URLs", () => {
    expect(safeMediaUrl("https://cdn.example.com/v/1.mp4")).toBe("https://cdn.example.com/v/1.mp4");
    expect(safeMediaUrl(" http://127.0.0.1:8765/a.mp4 ")).toBe("http://127.0.0.1:8765/a.mp4");
    expect(safeMediaUrl("HTTPS://Example.com/x.mp4?sig=abc&e=1")).toBe("https://example.com/x.mp4?sig=abc&e=1");
  });

  it("refuses every other scheme and anything that could carry markup", () => {
    for (const bad of [
      "javascript:alert(1)",
      "JaVaScRiPt:alert(1)",
      "data:video/mp4;base64,AAAA",
      "blob:https://x/1",
      "file:///etc/passwd",
      "stub://videos/1.mp4",
      "s3://bucket/key.mp4",
      "//cdn.example.com/a.mp4",
      "/local/a.mp4",
      "https://a.com/\"><script>alert(1)</script>",
      "https://a.com/a b.mp4",
      "https://a.com/a\n.mp4",
      "https://user:pass@a.com/a.mp4",
      "https:///nohost",
      "https://" + "a".repeat(3000) + ".com",
      "",
      null,
      42,
      { toString: () => "https://a.com" },
    ]) {
      expect(safeMediaUrl(bad)).toBeNull();
    }
  });

  it("takes the first safe candidate", () => {
    expect(firstSafeMediaUrl("stub://x", null, "https://a.com/v.mp4")).toBe("https://a.com/v.mp4");
    expect(firstSafeMediaUrl("stub://x")).toBeNull();
  });
});

describe("gate reports", () => {
  it("parses the engine's report and ignores junk", () => {
    const g = parseGates({ ok: false, failed: ["loudness"], gates: { file_ok: { ok: true, value: "ok" }, loudness: { ok: false, value: -21.2, limit: "-19..-13" }, bad: 3 } });
    expect(g).toEqual([
      { name: "file_ok", ok: true, value: "ok", limit: null },
      { name: "loudness", ok: false, value: -21.2, limit: "-19..-13" },
    ]);
    expect(parseGates(null)).toEqual([]);
    expect(parseGates({})).toEqual([]);
    expect(parseGates({ gates: [1, 2] })).toEqual([]);
  });
});
