/**
 * Pure mapping from database rows to the Map's record types. No I/O, so it is unit-tested without a database.
 * Nothing here invents a number: values are copied from rows or computed by derive.ts.
 */
import { DEPARTMENTS } from "./catalog";
import { safeMediaUrl } from "../media";
import type {
  Agent,
  AgentState,
  Approval,
  AdTestTerms,
  ApprovalKind,
  DepartmentId,
  Hook,
  InputKind,
  InputState,
  LogEntry,
  PausedAd,
  Platform,
  Presenter,
  TrendItem,
  TrendKind,
  VideoStatus,
} from "./types";

export const roleSlug = (role: string): string => role.toLowerCase().replace(/[^a-z]+/g, "-");
export const agentId = (profileId: string, dept: DepartmentId, role: string): string =>
  `${profileId}-${dept}-${roleSlug(role)}`;

/** Presentation only: a stable colour for a placeholder tile, from an id. */
export function hueFor(id: string): number {
  let h = 2166136261;
  for (let i = 0; i < id.length; i++) {
    h ^= id.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0) % 360;
}

export const num = (v: unknown): number => (v === null || v === undefined ? 0 : Number(v));
const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const strOrNull = (v: unknown): string | null => (typeof v === "string" && v.trim() ? v.trim() : null);
const numOrNull = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : typeof v === "string" && v.trim() !== "" && Number.isFinite(Number(v)) ? Number(v) : null);

/* ---------- approvals ---------- */

export interface ApprovalKindInfo {
  kind: ApprovalKind;
  departmentId: DepartmentId;
  role: string;
}

/** Engine kinds: post_batch (organic posts), ad_test (the paid test), budget_move, claims_review. */
export function approvalKindInfo(dbKind: string): ApprovalKindInfo | null {
  switch (dbKind) {
    case "post_batch":
    case "post":
      return { kind: "post", departmentId: "publishing", role: "Scheduler" };
    case "ad_test":
      return { kind: "ad_test", departmentId: "publishing", role: "Ad uploader" };
    case "budget_move":
    case "budget":
      return { kind: "budget", departmentId: "testing", role: "Budget mover" };
    case "claims_review":
    case "claims":
      return { kind: "claims", departmentId: "scripts", role: "Claims checker" };
    default:
      return null;
  }
}

/* ---------- roster and log ---------- */

export interface LogRow {
  id: string;
  ts: Date | string;
  agent: string;
  department: string;
  message: string;
  status: string;
  is_demo: boolean;
}

export interface ApprovalRef {
  id: string;
  kind: string;
  state: string;
  created_at: Date | string;
}

const ms = (d: Date | string): number => (d instanceof Date ? d.getTime() : Date.parse(d));
export const toIso = (d: Date | string): string => new Date(ms(d)).toISOString();

/**
 * The engine writes an approval and its "waiting_for_you" log line together. Pair each waiting line with the
 * nearest unclaimed approval of the same department (within 10 minutes). Returns logId -> approval ref.
 */
export function matchWaiting(waiting: LogRow[], approvals: ApprovalRef[]): Map<string, ApprovalRef> {
  const out = new Map<string, ApprovalRef>();
  const claimed = new Set<string>();
  const ordered = [...waiting].sort((a, b) => ms(a.ts) - ms(b.ts));
  for (const row of ordered) {
    let best: ApprovalRef | null = null;
    let bestGap = 10 * 60_000 + 1;
    for (const ap of approvals) {
      if (claimed.has(ap.id)) continue;
      const info = approvalKindInfo(ap.kind);
      if (!info || info.departmentId !== row.department) continue;
      const gap = Math.abs(ms(ap.created_at) - ms(row.ts));
      if (gap < bestGap) {
        best = ap;
        bestGap = gap;
      }
    }
    if (best) {
      claimed.add(best.id);
      out.set(row.id, best);
    }
  }
  return out;
}

export function logEntry(row: LogRow, profileId: string, match: ApprovalRef | undefined): LogEntry {
  let status: LogEntry["status"];
  let approvalId: string | undefined;
  if (row.status === "waiting_for_you") {
    if (match && match.state !== "approved") {
      status = "waiting";
      approvalId = match.id;
    } else status = "done";
  } else if (row.status === "running") status = "running";
  else if (row.status === "failed") status = "failed";
  else status = "done";
  const dept = row.department as DepartmentId;
  return {
    id: row.id,
    at: toIso(row.ts),
    agentId: agentId(profileId, dept, row.agent),
    agentName: row.agent,
    departmentId: dept,
    message: row.message,
    status,
    ...(approvalId ? { approvalId } : {}),
    isDemo: row.is_demo,
  };
}

/** One named agent per role (the workers the engine has). State comes from its log lines and open approvals. */
export function buildRoster(
  profileId: string,
  isDemo: boolean,
  latestStatusByAgent: Map<string, string>,
  waitingAgents: Set<string>,
): Agent[] {
  const out: Agent[] = [];
  for (const d of DEPARTMENTS) {
    for (const role of d.roles) {
      let state: AgentState = "idle";
      if (waitingAgents.has(role)) state = "waiting";
      else if (latestStatusByAgent.get(role) === "running") state = "working";
      out.push({ id: agentId(profileId, d.id, role), departmentId: d.id, role, name: role, state, isDemo });
    }
  }
  return out;
}

/* ---------- content ---------- */

export interface TrendRow {
  id: string;
  kind: string;
  title: string;
  evidence_url: string | null;
  score: string | number | null;
  data: unknown;
  source: string | null;
  evidence: string | null;
  observed: unknown;
  is_demo: boolean;
}

const OBSERVED_METRICS: [string, string][] = [
  ["views", "views"],
  ["uses", "uses"],
  ["posts", "posts using it"],
  ["median_views", "median views"],
  ["likes", "likes"],
];

export function trendItem(r: TrendRow): TrendItem {
  const kind = (["format", "hook", "sound", "ad"].includes(r.kind) ? r.kind : "format") as TrendKind;
  const data = isObj(r.data) ? r.data : {};
  const observed = isObj(r.observed) ? r.observed : null;
  let metricLabel: string | null = null;
  let metricValue: number | null = null;
  const explicit = numOrNull(data.metric_value);
  if (explicit !== null) {
    metricValue = explicit;
    metricLabel = strOrNull(data.metric_label) ?? "count";
  } else if (observed) {
    for (const [key, label] of OBSERVED_METRICS) {
      const v = numOrNull(observed[key]);
      if (v !== null) {
        metricValue = v;
        metricLabel = label;
        break;
      }
    }
  }
  const source = r.source ?? "unknown";
  const seed = r.evidence === "seed" || source === "seed";
  // The evidence link is untrusted: plain http(s) only. A link may also sit in the `evidence` column.
  const url = safeMediaUrl(r.evidence_url) ?? safeMediaUrl(r.evidence);
  const evidence =
    strOrNull(data.evidence_text) ??
    (seed
      ? "Built-in list entry: a hand-written format or hook structure, not live data."
      : url
        ? `Source: ${source}.`
        : `Source: ${source}. No evidence link was recorded.`);
  return {
    id: r.id,
    kind,
    title: r.title,
    evidence,
    metricLabel,
    metricValue,
    change: numOrNull(data.change_pct),
    sampleSize: numOrNull(data.sample_size),
    source,
    evidenceUrl: seed ? null : url,
    seed,
    isDemo: r.is_demo,
  };
}

export interface HookRow {
  id: string;
  batch_key: string;
  text: string;
  angle: string | null;
  claims: unknown;
  status: string;
  reject_reasons: unknown;
  script: string | null;
  is_demo: boolean;
}

export function hookItem(r: HookRow, index: number): Hook {
  const reasons = Array.isArray(r.reject_reasons) ? r.reject_reasons.map(String) : [];
  const claims = Array.isArray(r.claims) ? r.claims.map((c) => (typeof c === "string" ? c : JSON.stringify(c))) : [];
  const flagged = r.status === "rejected";
  const note = flagged
    ? `Held back by the Claims checker: ${reasons.length ? reasons.join("; ") : "no reason recorded"}.`
    : claims.length
      ? `Checked against the allowed claims list. Claims used: ${claims.join("; ")}.`
      : "Checked against the allowed claims list. No product claim made.";
  return {
    id: r.id,
    briefId: r.batch_key,
    index,
    angle: r.angle ?? "General",
    text: r.text,
    script: r.script && r.script.trim() ? r.script : "No script has been written for this hook yet.",
    claimsStatus: flagged ? "flagged" : "passed",
    claimsNote: note,
    isDemo: r.is_demo,
  };
}

export interface AvatarRow {
  id: string;
  name: string;
  picked_by_user: boolean;
  meta: unknown;
  is_demo: boolean;
}

export function presenterItem(r: AvatarRow): Presenter {
  const meta = isObj(r.meta) ? r.meta : {};
  const hue = numOrNull(meta.hue);
  const words = r.name.trim().split(/\s+/).filter(Boolean);
  const initials = (words.length > 1 ? words[0][0] + words[words.length - 1][0] : r.name.slice(0, 2)).toUpperCase();
  return {
    id: r.id,
    label: r.name,
    description: strOrNull(meta.description) ?? "Synthetic presenter.",
    hue: hue !== null ? ((Math.round(hue) % 360) + 360) % 360 : hueFor(r.id),
    initials,
    picked: r.picked_by_user,
    isDemo: r.is_demo,
  };
}

/**
 * posts.state -> the Map's post status. Failed posts are not counted; needs_audit, auth_expired and rejected
 * need the owner and are reported separately (MapSnapshot.postIssues).
 */
export function postStatus(state: string): VideoStatus | null {
  switch (state) {
    case "awaiting_approval":
      return "ready";
    case "queued":
    case "publishing":
    case "sandboxed":
    case "rate_limited": // waits for the platform's window, then retries by itself
      return "queued";
    case "posted":
      return "posted";
    default:
      return null;
  }
}

export const PLATFORM_IDS: Platform[] = ["tiktok", "reels", "shorts"];
export const isPlatform = (p: string): p is Platform => (PLATFORM_IDS as string[]).includes(p);

/** "Hook A" -> "A" */
export const hookLetter = (label: string): string => label.replace(/^hook\s+/i, "").trim() || label;

/** Sources that are not live data. */
const NOT_LIVE_SOURCES = ["seed", "stub", "demo", "unknown"];

/**
 * Inputs, read from what supplies them: the brand kit (brief, product page, past ads, reviews, voice, media library),
 * trend rows from a live source, a connected ad account. Outputs (videos made) never count as an input.
 * The seed trend list is "builtin": it exists, but it is a hand-written list, not a live feed.
 */
export function inputFlags(args: {
  extra: unknown;
  productUrl: string | null;
  voiceNotes: string | null;
  trendSources: string[];
  adAccountConnected: boolean;
}): { inputs: Record<InputKind, InputState>; notes: Partial<Record<InputKind, string>> } {
  const extra = isObj(args.extra) ? args.extra : {};
  const nonEmptyList = (v: unknown) => Array.isArray(v) && v.length > 0;
  const on = (b: boolean): InputState => (b ? "connected" : "missing");
  const live = args.trendSources.filter((x) => !NOT_LIVE_SOURCES.includes(x));
  const trends: InputState = live.length ? "connected" : args.trendSources.length ? "builtin" : "missing";
  const notes: Partial<Record<InputKind, string>> = {};
  if (trends === "builtin") notes.trends = "built-in list, not live";
  if (trends === "connected") notes.trends = `live: ${Array.from(new Set(live)).join(", ")}`;
  const media = nonEmptyList(extra.media) || nonEmptyList(extra.library);
  return {
    inputs: {
      brief: on(Boolean(strOrNull(extra.brief) ?? strOrNull(extra.description))),
      product: on(Boolean(strOrNull(args.productUrl))),
      pastAds: on(nonEmptyList(extra.past_ads)),
      trends,
      reviews: on(nonEmptyList(extra.reviews)),
      voice: on(Boolean(strOrNull(args.voiceNotes))),
      library: on(media),
      adAccount: on(args.adAccountConnected || Boolean(extra.ad_account)),
    },
    notes,
  };
}

/** The ad-test and approval payload fields the Approve screen shows. */
export function budgetDetails(payload: ApprovalPayload): { pauses: PausedAd[] | null; freesPerDay: number | null } {
  const moves = payload.moves;
  if (!Array.isArray(moves)) {
    // No move list: only a stated count of zero says "no pauses"; anything else is unknown.
    return { pauses: payloadNum(payload, "pauses") === 0 ? [] : null, freesPerDay: payloadNum(payload, "frees_usd_per_day") };
  }
  const pauses = moves
    .filter((m): m is Record<string, unknown> => isObj(m) && m.kind === "pause")
    .map((m) => ({ testId: String(m.test_id ?? ""), variant: strOrNull(m.variant) ?? "?", fromUsd: numOrNull(m.from_usd) ?? 0 }));
  return { pauses, freesPerDay: payloadNum(payload, "frees_usd_per_day") };
}

/** The paid test's terms exactly as the engine states them in an `ad_test` approval (every field optional). */
export function adTestTerms(payload: ApprovalPayload): AdTestTerms {
  return {
    variants: payloadNum(payload, "variants"),
    dailyUsdEach: payloadNum(payload, "daily_usd_each"),
    totalDailyUsd: payloadNum(payload, "total_daily_usd"),
    hours: payloadNum(payload, "hours"),
    maxTotalUsd: payloadNum(payload, "max_total_usd"),
  };
}

/** A budget proposal's money: per-day extra (extra_usd_per_day, older rows extra_usd) and the total maximum. */
export function budgetTerms(payload: ApprovalPayload): { extraPerDay: number | null; maxTotalUsd: number | null; unit: string | null } {
  return {
    extraPerDay: payloadNum(payload, "extra_usd_per_day") ?? payloadNum(payload, "extra_usd"),
    maxTotalUsd: payloadNum(payload, "max_total_usd"),
    unit: strOrNull(payload.unit),
  };
}

/** The lines on a claims_review approval, as the engine wrote them (`payload.lines`); empty when absent. */
export function claimLines(payload: ApprovalPayload): string[] {
  return Array.isArray(payload.lines) ? payload.lines.filter((l): l is string => typeof l === "string" && l.trim() !== "") : [];
}

export function briefText(extra: unknown): string {
  const e = isObj(extra) ? extra : {};
  return strOrNull(e.brief) ?? strOrNull(e.description) ?? "";
}

export type ApprovalPayload = Record<string, unknown>;
export const payloadOf = (v: unknown): ApprovalPayload => (isObj(v) ? v : {});
export const payloadNum = (p: ApprovalPayload, key: string): number | null => numOrNull(p[key]);

export type { Approval };
