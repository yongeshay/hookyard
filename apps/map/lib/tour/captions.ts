/**
 * Tour mode captions: Hookyard's own wording, one line per beat. Edit freely.
 *
 * - `line` is shown when the beat has data; `empty` when it has none (the tour says so instead of faking it).
 * - {tokens} are filled from real values computed by derive.ts (tourFacts). Unknown tokens are left out.
 *   Available: {appName} {profile} {agents} {videosMade} {videosBefore} {trends} {formats} {hooks} {passed}
 *   {presenters} {picked} {variants} {ready} {queued} {posted} {tests} {winners} {waiting} {spendMoved}
 *   Tags that sit right after a number: {testsTag} {winnersTag} {postsTag} (empty when the figure is real).
 *   {spendText} ("$30 a day approved, sandbox: not spent") and {weekRange} ("Mon 7 Dec to Sun 13 Dec (UTC)").
 * - White-label settings (`tourOpening`, `tourClosing`) replace the opening and closing lines when set.
 * - Captions are plain text. They are rendered as text, never as HTML.
 */
import { tourBeatEmpty, type TourFacts } from "../data/derive";
import type { BeatId } from "./beats";

export interface BeatCaption {
  line: string;
  /** Used when the beat's data is empty. */
  empty?: string;
  /** Used instead of `line` when sandbox mode is on (optional). */
  sandbox?: string;
}

export const TOUR_CAPTIONS: Record<BeatId, BeatCaption> = {
  open: {
    line: "{agents} AI agents made {videosMade} finished videos this week ({weekRange})",
    empty: "{agents} AI agents, ready for their first brief",
  },
  map: {
    line: "This is the whole map, running on {profile}",
  },
  trends: {
    line: "Trend Research: {trends} signals on file, {formats} formats. Built-in list unless a live source is connected",
    empty: "Trend Research has no trend signals yet",
  },
  scripts: {
    line: "One brief became {hooks} hooks, each checked against your claims",
    empty: "No brief yet, so no hooks yet",
  },
  creators: {
    line: "{presenters} synthetic presenters. You picked {picked}",
    empty: "No presenters yet for this brand",
  },
  finished: {
    line: "Voice and Edit finished {videosMade} videos this week: base videos plus their variants",
    empty: "No finished videos yet",
  },
  variants: {
    line: "One video, {variants} hooks: a new first three seconds each",
    empty: "No variants yet",
  },
  publishing: {
    line: "Publishing: {posted} posted, {queued} queued, {ready} waiting for you",
    sandbox: "Publishing: {queued} queued{postsTag}, {ready} waiting for you. Nothing is really posted",
    empty: "Nothing is queued for posting yet",
  },
  testing: {
    line: "{tests} ad tests this week{testsTag}. {winners} winners{winnersTag} get the budget",
    empty: "No ad tests yet",
  },
  approve: {
    line: "Nothing goes live until you tap Approve. {waiting} waiting now",
    empty: "Nothing goes live without your tap. Nothing is waiting right now",
  },
  close: {
    line: "Start with one brief. {appName} does the rest",
  },
};

/** Fills {tokens}; a token without a value is dropped, so a caption never shows a made-up number. */
export function fillCaption(template: string, values: Record<string, string | number | undefined>): string {
  return template
    .replace(/\{([a-zA-Z]+)\}/g, (_, key: string) => {
      const v = values[key];
      if (v === undefined) return "";
      return typeof v === "number" ? Math.round(v).toLocaleString("en-US") : v;
    })
    .replace(/\s{2,}/g, " ")
    .trim();
}

/** The caption for one beat: white-label override for open and close, empty or sandbox wording where it applies. */
export function captionFor(
  beat: BeatId,
  facts: TourFacts,
  overrides: { tourOpening?: string; tourClosing?: string } = {},
): { text: string; empty: boolean } {
  const c = TOUR_CAPTIONS[beat];
  const empty = tourBeatEmpty(beat, facts);
  const values: Record<string, string | number> = { ...facts, sandbox: facts.sandbox ? "on" : "off" };
  const custom = beat === "open" ? overrides.tourOpening?.trim() : beat === "close" ? overrides.tourClosing?.trim() : "";
  let template: string;
  if (custom) template = custom;
  else if (empty && c.empty) template = c.empty;
  else if (facts.sandbox && c.sandbox) template = c.sandbox;
  else template = c.line;
  return { text: fillCaption(template, values).slice(0, 200), empty };
}
