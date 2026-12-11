/**
 * The week the Map reports on: Monday 00:00 to the next Monday 00:00 in the profile's time zone (default UTC).
 * Pure (Intl only), so it is unit-tested without a database. Used by the Postgres provider (query bounds) and
 * by the demo provider (a fixed clock).
 */
import type { WeekWindow } from "./types";

export const DEFAULT_TIME_ZONE = "UTC";

/** A valid IANA zone name, or null. Garbage in the brand kit never reaches a query. */
export function validTimeZone(v: unknown): string | null {
  if (typeof v !== "string" || !v.trim() || v.length > 64) return null;
  try {
    new Intl.DateTimeFormat("en-US", { timeZone: v.trim() });
    return v.trim();
  } catch {
    return null;
  }
}

interface Parts {
  y: number;
  m: number;
  d: number;
  h: number;
  min: number;
  s: number;
  /** 0 = Sunday .. 6 = Saturday */
  dow: number;
}

function partsIn(ms: number, timeZone: string): Parts {
  const f = new Intl.DateTimeFormat("en-US", {
    timeZone,
    hourCycle: "h23",
    year: "numeric",
    month: "numeric",
    day: "numeric",
    hour: "numeric",
    minute: "numeric",
    second: "numeric",
    weekday: "short",
  });
  const get: Record<string, string> = {};
  for (const p of f.formatToParts(new Date(ms))) get[p.type] = p.value;
  const dow = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].indexOf(get.weekday);
  return { y: +get.year, m: +get.month, d: +get.day, h: +get.hour % 24, min: +get.minute, s: +get.second, dow };
}

/** The UTC instant at which the wall clock in `timeZone` reads y-m-d 00:00:00. */
function localMidnightMs(y: number, m: number, d: number, timeZone: string): number {
  let guess = Date.UTC(y, m - 1, d);
  for (let i = 0; i < 3; i++) {
    const p = partsIn(guess, timeZone);
    const shown = Date.UTC(p.y, p.m - 1, p.d, p.h, p.min, p.s);
    const diff = shown - Date.UTC(y, m - 1, d);
    if (diff === 0) return guess;
    guess -= diff;
  }
  return guess;
}

const pad = (n: number) => String(n).padStart(2, "0");
const ymd = (y: number, m: number, d: number) => `${y}-${pad(m)}-${pad(d)}`;

/** Monday-start week containing `now` in `timeZone`. `end` is exclusive (next Monday 00:00 local). */
export function weekWindow(now: Date | number, timeZone: string = DEFAULT_TIME_ZONE): WeekWindow {
  const tz = validTimeZone(timeZone) ?? DEFAULT_TIME_ZONE;
  const ms = typeof now === "number" ? now : now.getTime();
  const p = partsIn(ms, tz);
  const back = (p.dow + 6) % 7; // days since Monday
  const monday = new Date(Date.UTC(p.y, p.m - 1, p.d - back));
  const nextMonday = new Date(Date.UTC(p.y, p.m - 1, p.d - back + 7));
  const sunday = new Date(Date.UTC(p.y, p.m - 1, p.d - back + 6));
  const start = localMidnightMs(monday.getUTCFullYear(), monday.getUTCMonth() + 1, monday.getUTCDate(), tz);
  const end = localMidnightMs(nextMonday.getUTCFullYear(), nextMonday.getUTCMonth() + 1, nextMonday.getUTCDate(), tz);
  return {
    start: new Date(start).toISOString(),
    end: new Date(end).toISOString(),
    timeZone: tz,
    firstDay: ymd(monday.getUTCFullYear(), monday.getUTCMonth() + 1, monday.getUTCDate()),
    lastDay: ymd(sunday.getUTCFullYear(), sunday.getUTCMonth() + 1, sunday.getUTCDate()),
  };
}

const dayFmt = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });

/** "Mon 7 Dec to Sun 13 Dec (UTC)". The days are calendar dates in the window's own zone. */
export function formatWindow(w: Pick<WeekWindow, "firstDay" | "lastDay" | "timeZone">): string {
  const a = dayFmt.format(new Date(`${w.firstDay}T00:00:00Z`));
  const b = dayFmt.format(new Date(`${w.lastDay}T00:00:00Z`));
  return `${a} to ${b} (${w.timeZone})`;
}

/** True when the ISO timestamp falls inside the window. */
export function inWindow(iso: string, w: Pick<WeekWindow, "start" | "end">): boolean {
  const t = Date.parse(iso);
  return t >= Date.parse(w.start) && t < Date.parse(w.end);
}
