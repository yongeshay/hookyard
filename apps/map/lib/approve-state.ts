/**
 * Optimistic approvals. A tap changes the screen at once; the server write follows. A failed write puts the card
 * back with the error; a saved one is dropped as soon as the server snapshot shows the same state.
 */
import type { Approval, Decision } from "./data/types";

export type Choice = Decision | "pending";

export interface OptimisticEntry {
  choice: Choice;
  status: "saving" | "saved" | "failed";
  error?: string;
}

export type Optimistic = Record<string, OptimisticEntry>;

export type OptimisticAction =
  | { type: "start"; id: string; choice: Choice }
  | { type: "success"; id: string }
  | { type: "fail"; id: string; error: string }
  | { type: "dismiss"; id: string }
  | { type: "reconcile"; open: Pick<Approval, "id" | "snoozed">[]; approvedIds: string[] };

export function optimisticReducer(state: Optimistic, a: OptimisticAction): Optimistic {
  switch (a.type) {
    case "start":
      return { ...state, [a.id]: { choice: a.choice, status: "saving" } };
    case "success": {
      const e = state[a.id];
      return e ? { ...state, [a.id]: { ...e, status: "saved" } } : state;
    }
    case "fail": {
      const e = state[a.id];
      return e ? { ...state, [a.id]: { ...e, status: "failed", error: a.error } } : state;
    }
    case "dismiss": {
      if (!(a.id in state)) return state;
      const next = { ...state };
      delete next[a.id];
      return next;
    }
    case "reconcile": {
      let changed = false;
      const next: Optimistic = {};
      const approved = new Set(a.approvedIds);
      const open = new Map(a.open.map((x) => [x.id, x]));
      for (const [id, e] of Object.entries(state)) {
        if (e.status === "saved" && serverMatches(e.choice, open.get(id), approved.has(id))) {
          changed = true;
          continue;
        }
        next[id] = e;
      }
      return changed ? next : state;
    }
  }
}

function serverMatches(choice: Choice, open: Pick<Approval, "snoozed"> | undefined, approved: boolean): boolean {
  if (choice === "approved") return approved || !open;
  if (choice === "snoozed") return Boolean(open?.snoozed);
  return Boolean(open) && !open?.snoozed;
}

/**
 * The decisions the screen should show: the server's "Not yet" states, overridden by optimistic taps that have
 * not failed. Returns approval id -> decision (absent = pending).
 */
export function effectiveDecisions(server: Record<string, Decision>, opt: Optimistic): Record<string, Decision> {
  const out: Record<string, Decision> = { ...server };
  for (const [id, e] of Object.entries(opt)) {
    if (e.status === "failed") continue;
    if (e.choice === "pending") delete out[id];
    else out[id] = e.choice;
  }
  return out;
}

/** Splits approvals into the three lists of the approve screen. */
export function splitApprovals(
  open: Approval[],
  decisions: Record<string, Decision>,
  alreadyApproved: Approval[] = [],
): { pending: Approval[]; snoozed: Approval[]; done: Approval[] } {
  const pending = open.filter((a) => !decisions[a.id]);
  const snoozed = open.filter((a) => decisions[a.id] === "snoozed");
  const seen = new Set(alreadyApproved.map((a) => a.id));
  const done = [...open.filter((a) => decisions[a.id] === "approved" && !seen.has(a.id)), ...alreadyApproved];
  return { pending, snoozed, done };
}
