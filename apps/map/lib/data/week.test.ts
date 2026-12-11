import { describe, expect, it } from "vitest";
import { formatWindow, inWindow, validTimeZone, weekWindow } from "./week";

describe("weekWindow", () => {
  it("is Monday to Monday in UTC by default", () => {
    const w = weekWindow(Date.parse("2026-12-10T09:42:00Z")); // a Thursday
    expect(w).toMatchObject({ start: "2026-12-07T00:00:00.000Z", end: "2026-12-14T00:00:00.000Z", firstDay: "2026-12-07", lastDay: "2026-12-13", timeZone: "UTC" });
    expect(formatWindow(w)).toBe("Mon 7 Dec to Sun 13 Dec (UTC)");
  });
  it("starts a Sunday in the previous Monday's week, and Monday 00:00 in the new one", () => {
    expect(weekWindow(Date.parse("2026-12-13T23:59:59Z")).firstDay).toBe("2026-12-07");
    expect(weekWindow(Date.parse("2026-12-14T00:00:00Z")).firstDay).toBe("2026-12-14");
  });
  it("uses the profile's zone", () => {
    // 2026-12-14 03:00 UTC is still Sunday 22:00 in New York, and already Monday 16:00 in Auckland
    const t = Date.parse("2026-12-14T03:00:00Z");
    expect(weekWindow(t, "America/New_York")).toMatchObject({ firstDay: "2026-12-07", start: "2026-12-07T05:00:00.000Z" });
    expect(weekWindow(t, "Pacific/Auckland")).toMatchObject({ firstDay: "2026-12-14", start: "2026-12-13T11:00:00.000Z" });
  });
  it("is 7 calendar days across a daylight-saving change", () => {
    const w = weekWindow(Date.parse("2026-03-10T12:00:00Z"), "America/New_York"); // DST starts Sun 8 Mar
    expect(w.firstDay).toBe("2026-03-09");
    const w2 = weekWindow(Date.parse("2026-03-05T12:00:00Z"), "America/New_York");
    expect(Date.parse(w2.end) - Date.parse(w2.start)).toBe(7 * 86_400_000 - 3_600_000);
  });
  it("falls back to UTC for a bad zone and tests window membership", () => {
    expect(validTimeZone("Mars/Base")).toBeNull();
    expect(weekWindow(0, "Mars/Base").timeZone).toBe("UTC");
    const w = weekWindow(Date.parse("2026-12-10T00:00:00Z"));
    expect(inWindow("2026-12-07T00:00:00Z", w)).toBe(true);
    expect(inWindow("2026-12-14T00:00:00Z", w)).toBe(false);
    expect(inWindow("2026-12-06T23:59:59Z", w)).toBe(false);
  });
});
