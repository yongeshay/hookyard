/**
 * The 11 beats of the tour, in the order of the scene log (docs/PLAN.md section 1). Durations add up to 46.4 s,
 * the length of the reference walkthrough.
 */
import type { DepartmentId } from "../data/types";

export type BeatId =
  | "open"
  | "map"
  | "trends"
  | "scripts"
  | "creators"
  | "finished"
  | "variants"
  | "publishing"
  | "testing"
  | "approve"
  | "close";

export interface Beat {
  id: BeatId;
  title: string;
  durationMs: number;
  /** Department detail view that opens (others dim); null shows the whole map. */
  dept: DepartmentId | null;
  /** "phone": the approve card is shown over the map. */
  view: "map" | "dept" | "phone";
}

export const BEATS: Beat[] = [
  { id: "open", title: "Whole map", durationMs: 3000, dept: null, view: "map" },
  { id: "map", title: "Whole map, counters running", durationMs: 2000, dept: null, view: "map" },
  { id: "trends", title: "Trend Research", durationMs: 6000, dept: "trends", view: "dept" },
  { id: "scripts", title: "Scripts and Hooks", durationMs: 6000, dept: "scripts", view: "dept" },
  { id: "creators", title: "AI Creators", durationMs: 5000, dept: "creators", view: "dept" },
  { id: "finished", title: "Finished videos (Voice + Edit)", durationMs: 5000, dept: "edit", view: "dept" },
  { id: "variants", title: "Variants", durationMs: 6000, dept: "variants", view: "dept" },
  { id: "publishing", title: "Publishing", durationMs: 3000, dept: "publishing", view: "dept" },
  { id: "testing", title: "Testing", durationMs: 4000, dept: "testing", view: "dept" },
  { id: "approve", title: "Approve", durationMs: 4000, dept: null, view: "phone" },
  { id: "close", title: "Whole map, call to action", durationMs: 2400, dept: null, view: "map" },
];

export const TOUR_TOTAL_MS = BEATS.reduce((n, b) => n + b.durationMs, 0);
