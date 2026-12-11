import { describe, expect, it } from "vitest";
import { demoRecords } from "./data/demo";
import { approvalAuthorises, approvalTitle, hookName, sandboxCarryNote } from "./approvals";
import { startDisabledReason } from "./start";
import { MODAL_PREVIEW_MESSAGE, isModalFileUrl, mediaFailureMessage } from "./media";
import type { Approval, MapSnapshot } from "./data/types";

const snap = demoRecords("fernlight").snapshot;
const get = (k: Approval["kind"]) => snap.approvals.find((a) => a.kind === k)!;

describe("approval wording", () => {
  it("budget: per day, lists the ads it also pauses, says sandbox spends nothing", () => {
    const a = get("budget");
    expect(approvalTitle(a)).toMatch(/^3 winners want \$30 a day more ad spend$/);
    const lines = approvalAuthorises(a, snap);
    expect(lines[0]).toMatch(/Adds \$30 a day in total to the daily budget of 3 winning ads \(\$10 a day each\)/);
    expect(lines.join(" ")).toMatch(/Also pauses 3 losing ads \(Hook \w, Hook \w, Hook \w\), which frees \$15 a day/);
    expect(lines.at(-1)).toMatch(/Sandbox: the move is recorded and nothing is spent/);
  });
  it("names a paused hook once, whether the label is a letter or already Hook J", () => {
    expect(hookName("J")).toBe("Hook J");
    expect(hookName("Hook J")).toBe("Hook J");
  });
  it("budget without a pause list says so instead of staying silent", () => {
    const lines = approvalAuthorises({ ...get("budget"), pauses: null }, snap);
    expect(lines.join(" ")).toContain("does not list any ads to pause");
  });
  it("budget: states the total maximum, or says it is not stated", () => {
    const a = { ...get("budget"), maxTotalUsd: 90 };
    expect(approvalAuthorises(a, snap).join(" ")).toContain("at most $90 until the test ends");
    expect(approvalAuthorises({ ...a, maxTotalUsd: null }, snap).join(" ")).toContain("does not state a maximum total");
    expect(approvalAuthorises({ ...a, unit: "weird" }, snap).join(" ")).toContain('unit is "weird"');
  });
  it("post: organic posts only, never mentions an ad test as part of it", () => {
    const a = get("post");
    expect(approvalTitle(a)).toBe("9 organic posts ready to go out");
    const lines = approvalAuthorises(a, snap);
    expect(lines[0]).toMatch(/Releases 9 organic posts .* one variant per account/);
    expect(lines.join(" ")).toContain("Organic posts only: no ad is bought");
    expect(lines.join(" ")).not.toMatch(/starts a paid|ad test of/i);
  });
  it("ad_test: its own card with the terms and the maximum spend sentence", () => {
    const a = get("ad_test");
    expect(approvalTitle(a)).toBe("Start an ad test: 20 variants");
    const sandboxLines = approvalAuthorises(a, snap);
    expect(sandboxLines[0]).toBe("Starts a paid test of 20 variants at $5 a day each for 48 hours.");
    expect(sandboxLines[1]).toMatch(/^Sandbox: nothing is spent\. This approval will not carry over to live mode/);
    const live = { ...snap, mode: "live" } as MapSnapshot;
    expect(approvalAuthorises(a, live)[1]).toBe("Approving this allows up to $200 of ad spend.");
    expect(approvalAuthorises({ ...a, adTest: { ...a.adTest!, maxTotalUsd: null } }, live)[1]).toMatch(/does not state a maximum spend/);
  });
  it("claims: records a decision, rewrites nothing", () => {
    const a: Approval = { ...get("budget"), kind: "claims", hookIds: ["1", "2"], testIds: [], claimLines: ["a", "b"] };
    expect(approvalTitle(a)).toBe("2 hook lines need your call on a claim");
    expect(approvalAuthorises(a, snap)[0]).toMatch(/Records your decision on 2 flagged lines: Approve lets the engine use exactly these lines, Not yet keeps them out\. The Map rewrites and posts nothing/);
  });
  it("sandbox approvals never carry over to live: the database stamps every decision", () => {
    expect(sandboxCarryNote(snap, true)).toMatch(/never authorise a live post, ad test or budget change/);
    expect(sandboxCarryNote(snap, false)).toMatch(/kept in this browser only/);
    expect(sandboxCarryNote({ ...snap, mode: "live" } as MapSnapshot, true)).toBeNull();
  });
});

describe("start button reasons", () => {
  const ok = { remote: true, canWrite: true, gated: true, hasBrief: true };
  it("is enabled only for the owner of a database profile with a brief", () => {
    expect(startDisabledReason(ok)).toBeNull();
    expect(startDisabledReason({ ...ok, remote: false })).toMatch(/Demo data/);
    expect(startDisabledReason({ ...ok, canWrite: false, gated: false })).toMatch(/Read-only/);
    expect(startDisabledReason({ ...ok, canWrite: false })).toMatch(/Sign in/);
    expect(startDisabledReason({ ...ok, hasBrief: false })).toMatch(/no brief/);
  });
});

describe("modal preview state", () => {
  it("recognises the Modal file endpoint only", () => {
    expect(isModalFileUrl("https://acme--hookyard-files.modal.run/f/abc.mp4")).toBe(true);
    expect(isModalFileUrl("https://cdn.example.com/f/abc.mp4")).toBe(false);
    expect(isModalFileUrl("https://evil.modal.run.example.com/f/x")).toBe(false);
    expect(mediaFailureMessage("https://acme--hookyard-files.modal.run/f/abc.mp4")).toBe(MODAL_PREVIEW_MESSAGE);
    expect(mediaFailureMessage("https://cdn.example.com/a.mp4")).toMatch(/did not load/);
  });
});
