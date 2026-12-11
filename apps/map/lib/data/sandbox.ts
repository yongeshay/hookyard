/**
 * The sandbox switch as the engine sees it. The source of truth is the global setting `sandbox_state`
 * (`settings` row with profile_id null, value `{"on": bool, "off_since": ..., "changed_at": ...}`), read the way
 * engine/hookyard_engine/sandbox_state.py reads it. The environment variable HOOKYARD_SANDBOX is only the fallback
 * for a database that has no such row (before migration 008), and the other half of the two-key rule: a live action
 * needs both the database switch and the runner's own HOOKYARD_SANDBOX=0. Pure, so it is tested without a database.
 */
import type { SandboxInfo } from "./types";

export const SANDBOX_SETTING_KEY = "sandbox_state";

/** Same reading of HOOKYARD_SANDBOX as the engine (engine/hookyard_engine/config.py): on unless 0/false/no/off. */
export function sandboxOn(env: Record<string, string | undefined>): boolean {
  const v = env.HOOKYARD_SANDBOX;
  if (v === undefined || v.trim() === "") return true;
  return !["0", "false", "no", "off"].includes(v.trim().toLowerCase());
}

/**
 * The engine's rule: only `on: false` with a readable `off_since` timestamp is "off"; anything else in the row
 * (missing `on`, off without a timestamp, nonsense) is on, so a damaged setting fails closed.
 */
export function readSandboxSetting(value: unknown): { on: boolean; offSince: string | null; changedAt: string | null } {
  const v = value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
  const changedAt = typeof v.changed_at === "string" ? v.changed_at : null;
  if (v.on !== false) return { on: true, offSince: null, changedAt };
  const raw = v.off_since;
  const t = typeof raw === "string" ? Date.parse(raw) : NaN;
  if (!Number.isFinite(t)) return { on: true, offSince: null, changedAt };
  return { on: false, offSince: new Date(t).toISOString(), changedAt };
}

/** `row` is the setting's value, or undefined when the database has no `sandbox_state` row. */
export function resolveSandbox(row: unknown | undefined, env: Record<string, string | undefined>): SandboxInfo {
  const envOn = sandboxOn(env);
  if (row === undefined || row === null) {
    return { on: envOn, source: "env", dbOn: null, envOn, offSince: null, disagree: false };
  }
  const db = readSandboxSetting(row);
  return { on: db.on, source: "database", dbOn: db.on, envOn, offSince: db.offSince, disagree: db.on !== envOn };
}

/** The demo provider has no engine behind it: sandbox is on, nothing disagrees. */
export const DEMO_SANDBOX: SandboxInfo = { on: true, source: "demo", dbOn: null, envOn: true, offSince: null, disagree: false };

/** One plain sentence for the warning banner; null when the two agree. */
export function sandboxDisagreement(s: SandboxInfo): string | null {
  if (!s.disagree) return null;
  const word = (on: boolean) => (on ? "ON" : "OFF");
  return (
    `The database setting says sandbox is ${word(s.dbOn ?? s.on)}; this dashboard's HOOKYARD_SANDBOX says ${word(s.envOn)}. ` +
    `A live action needs both switches off, so nothing goes live while they differ. This screen follows the database setting. ` +
    `Check HOOKYARD_SANDBOX on the engine runner and on this site.`
  );
}
