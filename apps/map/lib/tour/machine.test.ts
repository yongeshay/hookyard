import { describe, expect, it } from "vitest";
import { BEATS, TOUR_TOTAL_MS } from "./beats";
import { captionFor, fillCaption, TOUR_CAPTIONS } from "./captions";
import { INITIAL_TOUR, progress, publicState, resolveBeat, tourReducer, type TourAction, type TourState } from "./machine";
import { demoRecords } from "../data/demo";
import { emptySnapshot, tourFacts, weekStats } from "../data/derive";

const run = (actions: TourAction[], s: TourState = INITIAL_TOUR) => actions.reduce((acc, a) => tourReducer(acc, a), s);

describe("tour beats", () => {
  it("follows the 11 beats of the scene log, in order, about 46 seconds", () => {
    expect(BEATS.map((b) => b.id)).toEqual([
      "open", "map", "trends", "scripts", "creators", "finished", "variants", "publishing", "testing", "approve", "close",
    ]);
    expect(BEATS.map((b) => b.dept)).toEqual([
      null, null, "trends", "scripts", "creators", "edit", "variants", "publishing", "testing", null, null,
    ]);
    expect(TOUR_TOTAL_MS).toBe(46_400);
    for (const b of BEATS) expect(TOUR_CAPTIONS[b.id].line.length).toBeGreaterThan(0);
  });
});

describe("tour state machine", () => {
  it("plays through every beat in order and finishes", () => {
    let s = run([{ type: "start" }]);
    expect(s).toMatchObject({ active: true, index: 0, playing: true });
    const seen = [s.index];
    for (let t = 0; t < TOUR_TOTAL_MS + 1000; t += 100) {
      s = tourReducer(s, { type: "tick", dt: 100 });
      if (seen[seen.length - 1] !== s.index) seen.push(s.index);
    }
    expect(seen).toEqual(BEATS.map((_, i) => i));
    expect(s).toMatchObject({ finished: true, playing: false, index: BEATS.length - 1 });
    expect(progress(s)).toBe(1);
  });

  it("a large tick crosses several beats and carries the remainder", () => {
    const s = run([{ type: "start" }, { type: "tick", dt: 3000 + 2000 + 1500 }]);
    expect(s.index).toBe(2);
    expect(s.elapsed).toBe(1500);
  });

  it("pause stops time; resume continues where it was", () => {
    let s = run([{ type: "start" }, { type: "tick", dt: 1000 }, { type: "pause" }, { type: "tick", dt: 10_000 }]);
    expect(s).toMatchObject({ index: 0, elapsed: 1000, playing: false });
    s = run([{ type: "toggle" }, { type: "tick", dt: 2500 }], s);
    expect(s).toMatchObject({ index: 1, elapsed: 500, playing: true });
  });

  it("next, prev and goTo jump to the start of a beat and clamp", () => {
    let s = run([{ type: "start" }, { type: "tick", dt: 1200 }, { type: "next" }]);
    expect(s).toMatchObject({ index: 1, elapsed: 0 });
    s = run([{ type: "prev" }, { type: "prev" }], s);
    expect(s.index).toBe(0);
    s = run([{ type: "goTo", index: 6 }], s);
    expect(s).toMatchObject({ index: 6, elapsed: 0, playing: true });
    s = run([{ type: "goTo", index: 99 }], s);
    expect(s.index).toBe(BEATS.length - 1);
    s = run([{ type: "next" }], s);
    expect(s.finished).toBe(true);
    s = run([{ type: "play" }], s);
    expect(s).toMatchObject({ index: 0, finished: false, playing: true });
  });

  it("does nothing while inactive, and exit resets", () => {
    expect(run([{ type: "next" }, { type: "tick", dt: 5000 }, { type: "goTo", index: 3 }])).toEqual(INITIAL_TOUR);
    const s = run([{ type: "start", index: 4 }, { type: "exit" }]);
    expect(s.active).toBe(false);
    expect(s.index).toBe(0);
  });

  it("reduced motion: a click-through that never advances by itself", () => {
    let s = run([{ type: "start", reducedMotion: true }]);
    expect(s.playing).toBe(false);
    s = run([{ type: "play" }, { type: "tick", dt: 60_000 }], s);
    expect(s).toMatchObject({ index: 0, elapsed: 0, playing: false });
    s = run([{ type: "next" }, { type: "next" }], s);
    expect(s.index).toBe(2);
    // turning reduced motion on mid-tour pauses it
    const p = run([{ type: "start" }, { type: "setReducedMotion", value: true }, { type: "tick", dt: 9000 }]);
    expect(p).toMatchObject({ playing: false, index: 0 });
  });

  it("starts paused on request (screenshot tests)", () => {
    const s = run([{ type: "start", index: 3, paused: true }, { type: "tick", dt: 9000 }]);
    expect(s).toMatchObject({ index: 3, playing: false });
  });

  it("resolves 1-based beat numbers and ids", () => {
    expect(resolveBeat(1)).toBe(0);
    expect(resolveBeat(11)).toBe(10);
    expect(resolveBeat("3")).toBe(2);
    expect(resolveBeat("variants")).toBe(6);
    expect(resolveBeat(0)).toBeNull();
    expect(resolveBeat(12)).toBeNull();
    expect(resolveBeat("nope")).toBeNull();
    expect(publicState(run([{ type: "start", index: 6 }]))).toMatchObject({ beat: 7, id: "variants", dept: "variants" });
  });
});

describe("tour captions", () => {
  const snap = demoRecords("fernlight").snapshot;
  const facts = tourFacts(snap, "Hookyard");

  it("fill tokens from real values only", () => {
    expect(fillCaption("{videosMade} videos, {nope} done", { videosMade: 1240 })).toBe("1,240 videos, done");
    const open = captionFor("open", facts);
    expect(open.text).toContain(weekStats(snap).videosMade.toLocaleString("en-US"));
    expect(open.empty).toBe(false);
  });

  it("sandbox wording on Publishing, white-label overrides on open and close", () => {
    expect(captionFor("publishing", facts).text).toMatch(/sandbox: not posted/);
    expect(captionFor("open", facts, { tourOpening: "Welcome to {appName}" }).text).toBe("Welcome to Hookyard");
    expect(captionFor("close", facts, { tourClosing: "Book a call" }).text).toBe("Book a call");
    expect(captionFor("trends", facts, { tourOpening: "x" }).text).not.toBe("x");
  });

  it("an empty profile says so instead of showing numbers", () => {
    const empty = emptySnapshot(snap.profile, snap.agents, snap);
    const f = tourFacts(empty, "Hookyard");
    for (const id of ["trends", "scripts", "creators", "finished", "variants", "publishing", "testing", "approve"] as const) {
      const c = captionFor(id, f);
      expect(c.empty).toBe(true);
      expect(c.text).toBe(fillCaption(TOUR_CAPTIONS[id].empty!, { ...f, sandbox: "on" }));
    }
  });
});
