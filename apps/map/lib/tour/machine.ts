/**
 * Tour state machine. Pure: the component feeds it ticks (elapsed milliseconds) and user actions.
 * With reduced motion the tour never advances by itself: it is a click-through.
 */
import { BEATS, type Beat, type BeatId } from "./beats";

export interface TourState {
  active: boolean;
  /** 0-based beat index. */
  index: number;
  /** Milliseconds spent in the current beat. */
  elapsed: number;
  playing: boolean;
  finished: boolean;
  reducedMotion: boolean;
}

export type TourAction =
  | { type: "start"; reducedMotion?: boolean; index?: number; paused?: boolean }
  | { type: "exit" }
  | { type: "play" }
  | { type: "pause" }
  | { type: "toggle" }
  | { type: "next" }
  | { type: "prev" }
  | { type: "goTo"; index: number }
  | { type: "tick"; dt: number }
  | { type: "setReducedMotion"; value: boolean };

export const INITIAL_TOUR: TourState = {
  active: false,
  index: 0,
  elapsed: 0,
  playing: false,
  finished: false,
  reducedMotion: false,
};

const clamp = (i: number, beats: Beat[]) => Math.max(0, Math.min(beats.length - 1, Math.floor(i)));

export function tourReducer(s: TourState, a: TourAction, beats: Beat[] = BEATS): TourState {
  switch (a.type) {
    case "start": {
      const reducedMotion = a.reducedMotion ?? s.reducedMotion;
      return {
        active: true,
        index: clamp(a.index ?? 0, beats),
        elapsed: 0,
        playing: !reducedMotion && !a.paused,
        finished: false,
        reducedMotion,
      };
    }
    case "exit":
      return { ...INITIAL_TOUR, reducedMotion: s.reducedMotion };
    case "play":
      if (!s.active || s.reducedMotion) return s;
      if (s.finished) return { ...s, index: 0, elapsed: 0, finished: false, playing: true };
      return { ...s, playing: true };
    case "pause":
      return s.active ? { ...s, playing: false } : s;
    case "toggle":
      return tourReducer(s, { type: s.playing ? "pause" : "play" }, beats);
    case "next":
      if (!s.active) return s;
      if (s.index >= beats.length - 1) return { ...s, elapsed: beats[s.index].durationMs, playing: false, finished: true };
      return { ...s, index: s.index + 1, elapsed: 0, finished: false };
    case "prev":
      if (!s.active) return s;
      return { ...s, index: clamp(s.index - 1, beats), elapsed: 0, finished: false };
    case "goTo":
      if (!s.active) return s;
      return { ...s, index: clamp(a.index, beats), elapsed: 0, finished: false };
    case "tick": {
      if (!s.active || !s.playing || s.reducedMotion || !(a.dt > 0)) return s;
      let index = s.index;
      let elapsed = s.elapsed + a.dt;
      while (elapsed >= beats[index].durationMs) {
        if (index === beats.length - 1) {
          return { ...s, index, elapsed: beats[index].durationMs, playing: false, finished: true };
        }
        elapsed -= beats[index].durationMs;
        index += 1;
      }
      return { ...s, index, elapsed };
    }
    case "setReducedMotion":
      return { ...s, reducedMotion: a.value, playing: a.value ? false : s.playing };
  }
}

export function totalMs(beats: Beat[] = BEATS): number {
  return beats.reduce((n, b) => n + b.durationMs, 0);
}

export function beatStartMs(index: number, beats: Beat[] = BEATS): number {
  return beats.slice(0, index).reduce((n, b) => n + b.durationMs, 0);
}

/** 0..1 through the whole tour. */
export function progress(s: TourState, beats: Beat[] = BEATS): number {
  return Math.min(1, (beatStartMs(s.index, beats) + s.elapsed) / totalMs(beats));
}

/**
 * Accepts a 1-based beat number (1 to 11, as in the scene log) or a beat id; returns a 0-based index or null.
 */
export function resolveBeat(beat: number | string, beats: Beat[] = BEATS): number | null {
  if (typeof beat === "number" && Number.isInteger(beat) && beat >= 1 && beat <= beats.length) return beat - 1;
  if (typeof beat === "string") {
    if (/^\d+$/.test(beat)) return resolveBeat(Number(beat), beats);
    const i = beats.findIndex((b) => b.id === (beat as BeatId));
    return i >= 0 ? i : null;
  }
  return null;
}

/** Public view of the state, for window.hookyard.tour.state() and screenshot tests. */
export function publicState(s: TourState, beats: Beat[] = BEATS) {
  const b = beats[s.index];
  return {
    active: s.active,
    beat: s.index + 1,
    index: s.index,
    id: b.id,
    title: b.title,
    dept: b.dept,
    playing: s.playing,
    finished: s.finished,
    reducedMotion: s.reducedMotion,
    elapsedMs: Math.round(s.elapsed),
    beatMs: b.durationMs,
    totalMs: totalMs(beats),
    progress: Math.round(progress(s, beats) * 1000) / 1000,
    beats: beats.length,
  };
}
