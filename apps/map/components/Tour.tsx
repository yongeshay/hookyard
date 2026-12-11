"use client";

import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useStore } from "./store";
import { WeekFigures } from "./WeekFigures";
import { approvalTitle } from "@/lib/approvals";
import { tourFacts, weekStats } from "@/lib/data/derive";
import { BEATS } from "@/lib/tour/beats";
import { captionFor } from "@/lib/tour/captions";
import { INITIAL_TOUR, beatStartMs, publicState, resolveBeat, totalMs, tourReducer, type TourAction, type TourState } from "@/lib/tour/machine";

/** How often the tour asks the server for fresh numbers (database provider), so the counters keep running. */
const REFRESH_MS = 15_000;

function prefersReducedMotion(): boolean {
  if (typeof window === "undefined") return false;
  if (new URLSearchParams(window.location.search).get("motion") === "reduce") return true;
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function setParams(patch: Record<string, string | null>) {
  const url = new URL(window.location.href);
  for (const [k, v] of Object.entries(patch)) {
    if (v === null) url.searchParams.delete(k);
    else url.searchParams.set(k, v);
  }
  window.history.replaceState(null, "", url.pathname + url.search + url.hash);
}

export type TourLayout = "landscape" | "portrait";

const isFramed = () => new URLSearchParams(window.location.search).get("framed") === "1" && window.parent !== window;
const isWide = () => window.innerWidth > window.innerHeight * 0.8;

/** Portrait layout requested on a wide window (and not already inside the frame): show the 9:16 frame instead. */
export function needsFrame(): boolean {
  if (typeof window === "undefined") return false;
  return new URLSearchParams(window.location.search).get("layout") === "portrait" && !isFramed() && isWide();
}

function plainMapUrl(extra: Record<string, string> = {}): string {
  const url = new URL(window.location.href);
  for (const k of ["tour", "beat", "paused", "layout", "framed"]) url.searchParams.delete(k);
  for (const [k, v] of Object.entries(extra)) url.searchParams.set(k, v);
  url.hash = "";
  return url.pathname + url.search;
}

/** Tour state and controls, shared by the Play button and the overlay. */
export function useTour() {
  const { openDepartment, closeDepartment, setTourActive, remote } = useStore();
  const router = useRouter();
  const [state, dispatch] = useReducer((s: TourState, a: TourAction) => tourReducer(s, a), INITIAL_TOUR);
  const [layout, setLayout] = useState<TourLayout>("landscape");
  const stateRef = useRef(state);
  useEffect(() => {
    stateRef.current = state;
  }, [state]);

  const start = useCallback((opts: { beat?: number | string; paused?: boolean } = {}) => {
    const index = opts.beat !== undefined ? (resolveBeat(opts.beat) ?? 0) : 0;
    dispatch({ type: "start", index, paused: opts.paused, reducedMotion: prefersReducedMotion() });
    setParams({ tour: "1" });
  }, []);

  const exit = useCallback(() => {
    if (isFramed()) {
      window.parent.location.assign(plainMapUrl());
      return;
    }
    dispatch({ type: "exit" });
    closeDepartment();
    setParams({ tour: null, beat: null, paused: null, layout: null, framed: null });
    setLayout("landscape");
  }, [closeDepartment]);

  const toggleLayout = useCallback(() => {
    const beat = String(stateRef.current.index + 1);
    const goingPortrait = !document.documentElement.classList.contains("tour-portrait");
    if (goingPortrait && isWide()) {
      // A wide window gets the 9:16 frame (full page load, the frame runs its own tour).
      window.location.assign(plainMapUrl({ tour: "1", beat, layout: "portrait" }));
      return;
    }
    if (!goingPortrait && isFramed()) {
      window.parent.location.assign(plainMapUrl({ tour: "1", beat }));
      return;
    }
    setParams({ layout: goingPortrait ? "portrait" : null });
    setLayout(goingPortrait ? "portrait" : "landscape");
  }, []);

  // URL: ?tour=1 starts the tour; &beat=N (1 to 11 or a beat id), &paused=1, &layout=portrait, &motion=reduce.
  useEffect(() => {
    const q = new URLSearchParams(window.location.search);
    // eslint-disable-next-line react-hooks/set-state-in-effect -- read the URL once after mount
    if (q.get("layout") === "portrait") setLayout("portrait");
    if (q.get("tour") === "1" && !needsFrame()) {
      const beat = q.get("beat");
      dispatch({
        type: "start",
        index: beat ? (resolveBeat(beat) ?? 0) : 0,
        paused: q.get("paused") === "1",
        reducedMotion: prefersReducedMotion(),
      });
    }
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = () => dispatch({ type: "setReducedMotion", value: prefersReducedMotion() });
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  // Clock: requestAnimationFrame while playing.
  useEffect(() => {
    if (!state.playing) return;
    let last = performance.now();
    let raf = 0;
    const loop = (t: number) => {
      const dt = Math.min(250, t - last); // a background tab does not skip beats
      last = t;
      dispatch({ type: "tick", dt });
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [state.playing]);

  // Each beat opens its department view (the rest of the map dims behind it) or shows the whole map.
  const beat = BEATS[state.index];
  useEffect(() => {
    setTourActive(state.active);
    if (!state.active) return;
    if (beat.dept) openDepartment(beat.dept);
    else closeDepartment();
  }, [state.active, beat, openDepartment, closeDepartment, setTourActive]);

  useEffect(() => {
    if (!state.active) return;
    setParams({ beat: String(state.index + 1) });
  }, [state.active, state.index]);

  // Fresh numbers from the database while the tour runs: counters roll from the previous to the new real value.
  useEffect(() => {
    if (!state.active || !remote) return;
    const id = window.setInterval(() => router.refresh(), REFRESH_MS);
    return () => window.clearInterval(id);
  }, [state.active, remote, router]);

  // Keyboard: Space or K play/pause, arrows previous/next, Home restart, Esc exit.
  useEffect(() => {
    if (!state.active) return;
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (t && (t.closest("input, select, textarea") || t.isContentEditable)) return;
      if (e.key === "Escape") {
        e.preventDefault();
        exit();
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        dispatch({ type: "next" });
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        dispatch({ type: "prev" });
      } else if (e.key === "Home") {
        e.preventDefault();
        dispatch({ type: "goTo", index: 0 });
      } else if ((e.key === " " && !t?.closest("button, a")) || e.key === "k") {
        e.preventDefault();
        dispatch({ type: "toggle" });
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [state.active, exit]);

  // window.hookyard.tour: drive the tour from tests and screenshot scripts.
  useEffect(() => {
    const api = {
      start,
      goTo: (b: number | string) => {
        const i = resolveBeat(b);
        if (i === null) return false;
        if (!stateRef.current.active) dispatch({ type: "start", index: i, paused: true, reducedMotion: prefersReducedMotion() });
        else dispatch({ type: "goTo", index: i });
        return true;
      },
      play: () => dispatch({ type: "play" }),
      pause: () => dispatch({ type: "pause" }),
      next: () => dispatch({ type: "next" }),
      prev: () => dispatch({ type: "prev" }),
      exit,
      state: () => ({ ...publicState(stateRef.current), layout: document.documentElement.classList.contains("tour-portrait") ? "portrait" : "landscape" }),
    };
    window.hookyard = { ...(window.hookyard ?? { openDepartment, closeDepartment, departments: [] }), tour: api };
  }, [start, exit, openDepartment, closeDepartment]);

  return { state, dispatch, start, exit, layout, toggleLayout };
}

export type TourHandle = ReturnType<typeof useTour>;

/** Scales the whole map to fit above the tour band, so "whole map" beats show all of it. */
function useFitMap(active: boolean, portrait: boolean) {
  useEffect(() => {
    const root = document.documentElement;
    if (!active) {
      root.classList.remove("tour-on", "tour-portrait");
      root.style.removeProperty("--tour-map-scale");
      return;
    }
    root.classList.add("tour-on");
    root.classList.toggle("tour-portrait", portrait);
    const fit = () => {
      const map = document.querySelector<HTMLElement>("main.map");
      if (!map) return;
      const h = (sel: string) => document.querySelector<HTMLElement>(sel)?.getBoundingClientRect().height ?? 0;
      const band = h(".tour-band");
      const strip = h(".status-strip");
      const used = portrait ? band + h(".tour-controls") + strip : band + strip;
      const avail = window.innerHeight - used - 40;
      const scale = Math.min(1, avail / map.scrollHeight);
      root.style.setProperty("--tour-map-scale", String(Math.max(portrait ? 0.55 : 0.2, scale)));
    };
    fit();
    const ro = new ResizeObserver(fit);
    const map = document.querySelector<HTMLElement>("main.map");
    if (map) ro.observe(map);
    window.addEventListener("resize", fit);
    return () => {
      ro.disconnect();
      window.removeEventListener("resize", fit);
    };
  }, [active, portrait]);
}

export function PlayTourButton({ tour }: { tour: TourHandle }) {
  return (
    <button type="button" className="btn btn-primary tour-play" onClick={() => tour.start()} aria-label="Play tour: a guided walkthrough of this map">
      <span aria-hidden="true">▶</span> Play tour
    </button>
  );
}

/** The tour overlay: caption, This week counters, phone card, controls and progress. */
export function TourOverlay({ tour }: { tour: TourHandle }) {
  const { snapshot, settings, access } = useStore();
  const { state, dispatch, exit, layout, toggleLayout } = tour;
  const portrait = layout === "portrait";
  useFitMap(state.active, portrait);
  const facts = useMemo(() => tourFacts(snapshot, settings.appName), [snapshot, settings.appName]);
  const week = weekStats(snapshot);
  const playRef = useRef<HTMLButtonElement>(null);

  // Focus the controls when the tour starts, so the keyboard works at once.
  useEffect(() => {
    if (state.active) playRef.current?.focus();
  }, [state.active]);

  if (!state.active) return null;
  const beat = BEATS[state.index];
  const caption = captionFor(beat.id, facts, settings);
  const total = totalMs();
  const elapsedTotal = beatStartMs(state.index) + state.elapsed;

  return (
    <div className={`tour tour-${layout}${state.reducedMotion ? " tour-still" : ""}`} data-beat={beat.id}>
      {beat.view === "phone" && <PhoneCard />}
      <section className="tour-band" aria-label="Tour">
        <div className="tour-text">
          <p className="tour-step">
            <span className="num">
              {state.index + 1}/{BEATS.length}
            </span>{" "}
            {beat.title}
            {state.reducedMotion && <span className="tour-still-note"> · reduced motion: use Next</span>}
          </p>
          <p className={`tour-caption${caption.empty ? " is-empty" : ""}`} key={`${state.index}-${caption.text}`} aria-live="polite">
            {caption.text}
          </p>
          {beat.id === "close" && access.canWrite && (
            <Link href="/profiles/new" className="btn btn-amber tour-cta">
              Start with one brief
            </Link>
          )}
        </div>
        <dl className="tour-hud" aria-label={`This week, ${facts.weekRange}`}>
          <WeekFigures stats={week} />
        </dl>
        <div className="tour-controls">
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => dispatch({ type: "prev" })} disabled={state.index === 0} aria-label="Previous beat">
            ←
          </button>
          {state.reducedMotion ? null : (
            <button
              ref={playRef}
              type="button"
              className="btn btn-primary btn-sm tour-toggle"
              onClick={() => dispatch({ type: "toggle" })}
              aria-label={state.playing ? "Pause tour" : state.finished ? "Replay tour" : "Resume tour"}
            >
              {state.playing ? "❚❚ Pause" : state.finished ? "↺ Replay" : "▶ Resume"}
            </button>
          )}
          <button
            ref={state.reducedMotion ? playRef : undefined}
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => dispatch({ type: "next" })}
            disabled={state.finished}
            aria-label="Next beat"
          >
            →
          </button>
          <ol
            className="tour-progress"
            role="group"
            aria-label={`Tour progress: ${Math.round(elapsedTotal / 1000)} of ${Math.round(total / 1000)} seconds`}
          >
            {BEATS.map((b, i) => {
              const done = i < state.index ? 1 : i > state.index ? 0 : state.elapsed / b.durationMs;
              return (
                <li key={b.id} style={{ flexGrow: b.durationMs }}>
                  <button
                    type="button"
                    className={`tour-mark${i === state.index ? " is-current" : ""}`}
                    onClick={() => dispatch({ type: "goTo", index: i })}
                    aria-label={`Go to beat ${i + 1}: ${b.title}`}
                    aria-current={i === state.index ? "step" : undefined}
                  >
                    <span className="tour-fill" style={{ transform: `scaleX(${Math.min(1, done)})` }} />
                  </button>
                </li>
              );
            })}
          </ol>
          <span className="num tour-time" aria-hidden="true">
            {(elapsedTotal / 1000).toFixed(1)} / {(total / 1000).toFixed(1)} s
          </span>
          <button type="button" className="btn btn-ghost btn-sm" onClick={toggleLayout} aria-pressed={portrait} title="Frame the tour 9:16 for vertical screen recording">
            9:16
          </button>
          <button type="button" className="btn btn-ghost btn-sm" onClick={exit} aria-label="Exit tour (Esc)">
            Exit <span aria-hidden="true">✕</span>
          </button>
        </div>
      </section>
    </div>
  );
}

/** The approve beat: a phone card with what waits for the owner (preview only; the real screen is /approve). */
function PhoneCard() {
  const { snapshot } = useStore();
  const open = snapshot.approvals.filter((a) => !a.snoozed);
  const first = open.find((a) => a.kind === "budget") ?? open[0];
  const rest = open.filter((a) => a !== first);
  return (
    <div className="tour-phone-wrap">
      <div className="tour-phone" inert aria-label="Approve screen preview">
        <p className="tour-phone-eyebrow">Waits for you</p>
        {first ? (
          <>
            <p className="tour-phone-title">{approvalTitle(first)}</p>
            <div className="tour-phone-buttons">
              <span className="btn btn-primary">Approve</span>
              <span className="btn btn-ghost">Not yet</span>
            </div>
            {rest.map((a) => (
              <p key={a.id} className="tour-phone-row">
                <span>{approvalTitle(a)}</span>
                <span className="tour-phone-review">Review</span>
              </p>
            ))}
          </>
        ) : (
          <p className="tour-phone-title">Nothing is waiting right now.</p>
        )}
        {snapshot.mode === "sandbox" && <p className="tour-phone-note">Sandbox: approving records the decision; nothing is posted or spent, and it does not carry over to live mode.</p>}
      </div>
    </div>
  );
}

/**
 * 9:16 record layout on a wide screen: the tour runs inside a centred portrait frame (an iframe of this page),
 * so the page lays itself out for a phone-shaped window. window.hookyard.tour forwards to the frame.
 */
export function TourFrame() {
  const ref = useRef<HTMLIFrameElement>(null);
  const [src] = useState(() => {
    const url = new URL(window.location.href);
    url.searchParams.set("framed", "1");
    url.searchParams.set("tour", "1");
    url.searchParams.set("layout", "portrait");
    return url.pathname + url.search;
  });
  useEffect(() => {
    const inner = () => ref.current?.contentWindow?.hookyard?.tour;
    const call = <T,>(fn: (t: NonNullable<ReturnType<typeof inner>>) => T, fallback: T): T => {
      const t = inner();
      return t ? fn(t) : fallback;
    };
    window.hookyard = {
      ...(window.hookyard ?? { openDepartment: () => {}, closeDepartment: () => {}, departments: [] }),
      tour: {
        start: (o) => call((t) => t.start(o), undefined),
        goTo: (b) => call((t) => t.goTo(b), false),
        play: () => call((t) => t.play(), undefined),
        pause: () => call((t) => t.pause(), undefined),
        next: () => call((t) => t.next(), undefined),
        prev: () => call((t) => t.prev(), undefined),
        exit: () => call((t) => t.exit(), undefined),
        state: () => call<Record<string, unknown>>((t) => ({ ...t.state(), framed: true }), { active: false, framed: true }),
      },
    };
  }, []);
  return (
    <div className="tour-frame-page">
      <iframe ref={ref} className="tour-frame" src={src} title="Tour, 9:16 record layout" />
      <p className="tour-frame-note">9:16 record layout. Record the frame; press Exit inside it to leave.</p>
    </div>
  );
}
