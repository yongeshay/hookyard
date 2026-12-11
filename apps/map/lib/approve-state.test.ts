import { describe, expect, it } from "vitest";
import { effectiveDecisions, optimisticReducer, splitApprovals, type Optimistic } from "./approve-state";
import type { Approval } from "./data/types";

const ap = (id: string, extra: Partial<Approval> = {}): Approval => ({
  id, kind: "post", departmentId: "publishing", createdAt: "2026-12-10T00:00:00Z", agentIds: [], testIds: [],
  videoCount: 1, hookIds: [], amount: 0, isDemo: false, ...extra,
});

describe("optimistic approvals", () => {
  it("a tap hides the card at once; a failure brings it back with the error", () => {
    let s: Optimistic = {};
    s = optimisticReducer(s, { type: "start", id: "1", choice: "approved" });
    expect(effectiveDecisions({}, s)).toEqual({ "1": "approved" });
    expect(splitApprovals([ap("1"), ap("2")], effectiveDecisions({}, s)).pending.map((a) => a.id)).toEqual(["2"]);
    s = optimisticReducer(s, { type: "fail", id: "1", error: "Sign in first." });
    expect(s["1"]).toMatchObject({ status: "failed", error: "Sign in first." });
    expect(effectiveDecisions({}, s)).toEqual({});
    s = optimisticReducer(s, { type: "dismiss", id: "1" });
    expect(s).toEqual({});
  });

  it("a saved entry stays until the server shows the same state, then is dropped", () => {
    let s = optimisticReducer({}, { type: "start", id: "1", choice: "approved" });
    s = optimisticReducer(s, { type: "success", id: "1" });
    const same = optimisticReducer(s, { type: "reconcile", open: [ap("1")], approvedIds: [] });
    expect(same).toBe(s); // server not updated yet: keep showing the optimistic state
    s = optimisticReducer(s, { type: "reconcile", open: [], approvedIds: ["1"] });
    expect(s).toEqual({});
  });

  it("Not yet and Bring back", () => {
    let s = optimisticReducer({}, { type: "start", id: "1", choice: "snoozed" });
    expect(splitApprovals([ap("1")], effectiveDecisions({}, s)).snoozed.map((a) => a.id)).toEqual(["1"]);
    s = optimisticReducer(s, { type: "success", id: "1" });
    s = optimisticReducer(s, { type: "reconcile", open: [ap("1", { snoozed: true })], approvedIds: [] });
    expect(s).toEqual({});
    s = optimisticReducer(s, { type: "start", id: "1", choice: "pending" });
    expect(effectiveDecisions({ "1": "snoozed" }, s)).toEqual({});
    s = optimisticReducer(s, { type: "success", id: "1" });
    expect(optimisticReducer(s, { type: "reconcile", open: [ap("1", { snoozed: true })], approvedIds: [] })).toBe(s);
    expect(optimisticReducer(s, { type: "reconcile", open: [ap("1")], approvedIds: [] })).toEqual({});
  });

  it("an entry still saving is never dropped by reconcile", () => {
    const s = optimisticReducer({}, { type: "start", id: "1", choice: "approved" });
    expect(optimisticReducer(s, { type: "reconcile", open: [], approvedIds: ["1"] })).toBe(s);
  });

  it("splits into pending, not yet and approved without duplicates", () => {
    const done = [ap("9")];
    const r = splitApprovals([ap("1"), ap("2"), ap("3")], { "2": "snoozed", "3": "approved" }, done);
    expect(r.pending.map((a) => a.id)).toEqual(["1"]);
    expect(r.snoozed.map((a) => a.id)).toEqual(["2"]);
    expect(r.done.map((a) => a.id)).toEqual(["3", "9"]);
    expect(splitApprovals([ap("9")], { "9": "approved" }, done).done.map((a) => a.id)).toEqual(["9"]);
  });
});
