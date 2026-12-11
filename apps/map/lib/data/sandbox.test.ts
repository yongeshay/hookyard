import { describe, expect, it } from "vitest";
import { readSandboxSetting, resolveSandbox, sandboxDisagreement, sandboxOn } from "./sandbox";

describe("sandbox state", () => {
  it("reads HOOKYARD_SANDBOX like the engine", () => {
    expect(sandboxOn({})).toBe(true);
    expect(sandboxOn({ HOOKYARD_SANDBOX: " " })).toBe(true);
    for (const v of ["0", "false", "No", "OFF"]) expect(sandboxOn({ HOOKYARD_SANDBOX: v })).toBe(false);
    expect(sandboxOn({ HOOKYARD_SANDBOX: "1" })).toBe(true);
  });
  it("fails closed like engine/sandbox_state.get: only on=false with an off_since time is off", () => {
    expect(readSandboxSetting({ on: false, off_since: "2026-12-10T10:00:00+00:00" })).toMatchObject({ on: false, offSince: "2026-12-10T10:00:00.000Z" });
    expect(readSandboxSetting({ on: false }).on).toBe(true);
    expect(readSandboxSetting({ on: false, off_since: "nonsense" }).on).toBe(true);
    expect(readSandboxSetting({}).on).toBe(true);
    expect(readSandboxSetting(null).on).toBe(true);
    expect(readSandboxSetting("off").on).toBe(true);
    expect(readSandboxSetting({ on: "false", off_since: "2026-12-10T10:00:00Z" }).on).toBe(true);
  });
  it("the setting wins; the environment is only the fallback for a missing row", () => {
    expect(resolveSandbox({ on: true }, { HOOKYARD_SANDBOX: "0" })).toMatchObject({ on: true, source: "database", disagree: true });
    expect(resolveSandbox({ on: false, off_since: "2026-12-10T10:00:00Z" }, {})).toMatchObject({ on: false, envOn: true, disagree: true });
    expect(resolveSandbox({ on: true }, {})).toMatchObject({ on: true, disagree: false });
    expect(resolveSandbox(undefined, { HOOKYARD_SANDBOX: "0" })).toMatchObject({ on: false, source: "env", dbOn: null, disagree: false });
    expect(resolveSandbox(undefined, {})).toMatchObject({ on: true, source: "env" });
  });
  it("words the disagreement, and says nothing when they agree", () => {
    expect(sandboxDisagreement(resolveSandbox({ on: true }, {}))).toBeNull();
    const text = sandboxDisagreement(resolveSandbox({ on: false, off_since: "2026-12-10T10:00:00Z" }, { HOOKYARD_SANDBOX: "1" }))!;
    expect(text).toMatch(/database setting says sandbox is OFF/);
    expect(text).toMatch(/HOOKYARD_SANDBOX says ON/);
    expect(text).toMatch(/needs both switches off/);
  });
});
