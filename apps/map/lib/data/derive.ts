/**
 * Pure functions that turn records into the figures the Map shows.
 * Shared by server (building snapshots) and client (applying local decisions).
 */
import { DEPARTMENTS, INPUTS, PLATFORMS } from "./catalog";
import { formatWindow } from "./week";
import { DEMO_SANDBOX } from "./sandbox";
import type {
  AdTest,
  Agent,
  AgentState,
  Approval,
  BrandProfile,
  Decision,
  DepartmentSummary,
  InputStatus,
  MapSnapshot,
  NewProfileInput,
  PeriodFigures,
  PlatformSummary,
  SpendFigures,
  StatsScope,
  TestSummary,
  Video,
  VideoCount,
  WeekStats,
} from "./types";

const STATE_RANK: Record<AgentState, number> = { idle: 0, working: 1, waiting: 2 };

export function mergeState(states: AgentState[]): AgentState {
  return states.reduce<AgentState>(
    (acc, s) => (STATE_RANK[s] > STATE_RANK[acc] ? s : acc),
    "idle",
  );
}

export function inputStatuses(profile: BrandProfile): InputStatus[] {
  return INPUTS.map((i) => {
    const state = profile.inputs[i.kind] ?? "missing";
    return { ...i, state, connected: state === "connected", note: profile.inputNotes?.[i.kind] ?? null };
  });
}

export const emptySpend = (): SpendFigures => ({ realPerDay: 0, sandboxPerDay: 0, unitlessUsd: 0, moves: 0 });

export const emptyFigures = (): PeriodFigures => ({
  baseVideos: 0,
  variants: 0,
  finishedBefore: 0,
  adTests: 0,
  adTestsSimulated: 0,
  winners: 0,
  winnersSimulated: 0,
  spend: emptySpend(),
  variantsPerBaseMin: null,
  variantsPerBaseMax: null,
  musicOn: 0,
});

/** Finished videos, defined once: the base video plus each of its variants. */
export function finishedVideos(f: Pick<PeriodFigures, "baseVideos" | "variants">): number {
  return f.baseVideos + f.variants;
}

/** How a spend figure is written: each part says whether it is per day and whether anything was really spent. */
export function spendLines(sp: SpendFigures): { amount: number; text: string; tag: string | null }[] {
  const out: { amount: number; text: string; tag: string | null }[] = [];
  if (sp.realPerDay > 0) out.push({ amount: sp.realPerDay, text: `${formatMoney(sp.realPerDay)} a day approved`, tag: null });
  if (sp.sandboxPerDay > 0) out.push({ amount: sp.sandboxPerDay, text: `${formatMoney(sp.sandboxPerDay)} a day approved`, tag: "sandbox: not spent" });
  if (sp.unitlessUsd > 0) out.push({ amount: sp.unitlessUsd, text: `${formatMoney(sp.unitlessUsd)} approved`, tag: "unit not recorded" });
  return out.length ? out : [{ amount: 0, text: "$0", tag: null }];
}

/** "3 of 5 simulated", "simulated", or null when none of the rows is simulated. */
export function simulatedTag(total: number, simulated: number): string | null {
  if (total <= 0 || simulated <= 0) return null;
  return simulated >= total ? "simulated" : `${formatInt(simulated)} of ${formatInt(total)} simulated`;
}

export function summarizeDepartments(agents: Agent[]): DepartmentSummary[] {
  return DEPARTMENTS.map((d, i) => {
    const mine = agents.filter((a) => a.departmentId === d.id);
    const roleNames = [
      ...d.roles,
      ...Array.from(new Set(mine.map((a) => a.role))).filter((r) => !d.roles.includes(r)),
    ];
    const roles = roleNames
      .map((role) => {
        const ofRole = mine.filter((a) => a.role === role);
        return { role, count: ofRole.length, state: mergeState(ofRole.map((a) => a.state)) };
      })
      .filter((r) => r.count > 0);
    return {
      id: d.id,
      name: d.name,
      number: String(i + 1).padStart(2, "0"),
      blurb: d.blurb,
      agentCount: mine.length,
      roles,
      state: mergeState(mine.map((a) => a.state)),
    };
  });
}

export function totalAgents(agents: Agent[]): number {
  return agents.length;
}

export function countVideos(videos: Pick<Video, "platform" | "status">[]): VideoCount[] {
  const out: VideoCount[] = [];
  for (const p of PLATFORMS) {
    for (const status of ["ready", "queued", "posted"] as const) {
      out.push({
        platform: p.id,
        status,
        count: videos.filter((v) => v.platform === p.id && v.status === status).length,
      });
    }
  }
  return out;
}

export function summarizeTests(tests: Pick<AdTest, "state">[]): TestSummary {
  return {
    total: tests.length,
    winners: tests.filter((t) => t.state === "winner").length,
    testing: tests.filter((t) => t.state === "testing").length,
    paused: tests.filter((t) => t.state === "paused").length,
  };
}

export function platformSummaries(counts: VideoCount[]): PlatformSummary[] {
  return PLATFORMS.map((p) => {
    const of = (s: VideoCount["status"]) =>
      counts.filter((c) => c.platform === p.id && c.status === s).reduce((n, c) => n + c.count, 0);
    const ready = of("ready");
    const queued = of("queued");
    const posted = of("posted");
    return { platform: p.id, label: p.label, ready, queued, posted, total: ready + queued + posted };
  });
}

export function videosMade(counts: VideoCount[]): number {
  return counts.reduce((n, c) => n + c.count, 0);
}

export function readyToPost(counts: VideoCount[]): number {
  return counts.filter((c) => c.status === "ready").reduce((n, c) => n + c.count, 0);
}

/** The "This week" figures (or all time). Both come from rows in the matching period; see MapSnapshot.window. */
export function weekStats(s: MapSnapshot, scope: StatsScope = "week"): WeekStats {
  const f = scope === "week" ? s.week : s.allTime;
  return {
    scope,
    videosMade: finishedVideos(f),
    baseVideos: f.baseVideos,
    variants: f.variants,
    hooksTested: f.adTests,
    hooksSimulated: f.adTestsSimulated,
    winners: f.winners,
    winnersSimulated: f.winnersSimulated,
    spend: f.spend,
    spendMoved: f.spend.realPerDay + f.spend.sandboxPerDay + f.spend.unitlessUsd,
  };
}

export function approvalAmount(tests: Pick<AdTest, "proposedIncrease">[]): number {
  return tests.reduce((n, t) => n + t.proposedIncrease, 0);
}

export function pendingApprovals(s: MapSnapshot): Approval[] {
  return s.approvals;
}

/**
 * Applies the owner's local decisions (demo mode) to a snapshot, returning a new one:
 * approved budget proposals become approved budget moves, approved posting moves
 * ready videos to queued, approved claims decisions settle the flagged hooks, and
 * the waiting agents and log lines flip to done.
 */
export function applyDecisions(
  s: MapSnapshot,
  decisions: Record<string, Decision>,
  pickedOverrides: Record<string, boolean> = {},
): MapSnapshot {
  const approvedIds = new Set(
    Object.entries(decisions)
      .filter(([, d]) => d === "approved")
      .map(([id]) => id),
  );
  const approved = s.approvals.filter((a) => approvedIds.has(a.id));
  const waitingAgentIds = new Set(
    s.approvals.filter((a) => !approvedIds.has(a.id)).flatMap((a) => a.agentIds),
  );
  const releasedAgentIds = new Set(approved.flatMap((a) => a.agentIds));

  // Approved post batches move their videos from ready to queued: the batch's own per-platform counts when known,
  // otherwise every ready video.
  let videoCounts = s.videoCounts;
  for (const a of approved.filter((x) => x.kind === "post")) {
    videoCounts = videoCounts.map((c) => {
      const ready = videoCounts.find((r) => r.platform === c.platform && r.status === "ready")?.count ?? 0;
      const moved = a.platformCounts ? Math.min(ready, a.platformCounts[c.platform] ?? 0) : ready;
      if (c.status === "ready") return { ...c, count: c.count - moved };
      if (c.status === "queued") return { ...c, count: c.count + moved };
      return c;
    });
  }

  const budgetMoves = s.budgetMoves.map((m) =>
    approved.some((a) => a.kind === "budget" && `bm-${a.id}` === m.id)
      ? { ...m, status: "approved" as const }
      : m,
  );
  // A locally approved budget move counts in the week figures (demo mode): per day, sandbox when sandbox is on.
  const newlyApproved = approved.filter((a) => a.kind === "budget");
  const addSpend = (f: PeriodFigures): PeriodFigures => {
    if (!newlyApproved.length) return f;
    const sum = newlyApproved.reduce((n, a) => n + a.amount, 0);
    const spend = { ...f.spend, moves: f.spend.moves + newlyApproved.length };
    if (s.mode === "sandbox") spend.sandboxPerDay += sum;
    else spend.realPerDay += sum;
    return { ...f, spend };
  };

  const settledHookIds = new Set(
    approved.filter((a) => a.kind === "claims").flatMap((a) => a.hookIds),
  );

  return {
    ...s,
    videoCounts,
    budgetMoves,
    week: addSpend(s.week),
    allTime: addSpend(s.allTime),
    hooks: s.hooks.map((h) =>
      settledHookIds.has(h.id)
        ? { ...h, claimsNote: `${h.claimsNote} You approved this one; the claims check still shows flagged.` }
        : h,
    ),
    agents: s.agents.map((a) =>
      releasedAgentIds.has(a.id) && !waitingAgentIds.has(a.id) ? { ...a, state: "idle" as const } : a,
    ),
    log: s.log.map((l) =>
      l.approvalId && approvedIds.has(l.approvalId) ? { ...l, status: "done" as const } : l,
    ),
    approvals: s.approvals.filter((a) => !approvedIds.has(a.id)),
    presenters: s.presenters.map((p) =>
      p.id in pickedOverrides ? { ...p, picked: pickedOverrides[p.id] } : p,
    ),
  };
}

/** Snapshot for a profile that has just been created: roster exists, no work yet. */
export function emptySnapshot(
  profile: BrandProfile,
  roster: Agent[],
  base: Pick<MapSnapshot, "provider" | "mode" | "generatedAt" | "window"> & { sandboxState?: MapSnapshot["sandboxState"] },
): MapSnapshot {
  return {
    ...base,
    isDemo: profile.isDemo,
    profile,
    agents: roster.map((a) => ({ ...a, id: `${profile.id}-${a.id}`, state: "idle" as const })),
    log: [],
    videoCounts: countVideos([]),
    recentVideos: [],
    variantSet: null,
    window: base.window,
    week: emptyFigures(),
    allTime: emptyFigures(),
    recentVideosAll: [],
    testHours: null,
    voice: [],
    pipeline: null,
    sandboxState: base.sandboxState ?? DEMO_SANDBOX,
    trends: [],
    brief: null,
    hooks: [],
    presenters: [],
    testSummary: summarizeTests([]),
    testRows: [],
    proposalTests: [],
    budgetMoves: [],
    approvals: [],
  };
}

export function formatMoney(n: number): string {
  return `$${Math.round(n).toLocaleString("en-US")}`;
}

export function formatInt(n: number): string {
  return Math.round(n).toLocaleString("en-US");
}

export function formatPct(n: number, digits = 1): string {
  return `${(n * 100).toFixed(digits)}%`;
}

/** Builds a profile record from the New profile form. */
export function profileFromInput(input: NewProfileInput, id: string, isDemo: boolean): BrandProfile {
  return {
    id,
    name: input.name.trim(),
    product: input.product.trim(),
    brief: input.brief.trim(),
    productUrl: input.productUrl.trim(),
    voiceNotes: input.voiceNotes.trim(),
    allowedClaims: input.allowedClaims.map((c) => c.trim()).filter(Boolean),
    inputs: {
      brief: input.brief.trim().length > 0 ? "connected" : "missing",
      product: input.productUrl.trim().length > 0 ? "connected" : "missing",
      pastAds: "missing",
      trends: "missing",
      reviews: "missing",
      voice: input.voiceNotes.trim().length > 0 ? "connected" : "missing",
      library: "missing",
      adAccount: "missing",
    },
    hasBrandKit: true,
    createdAt: new Date().toISOString(),
    isDemo,
  };
}

/* ---------- Tour mode ---------- */

/** Every value a tour caption may show, computed from the snapshot. Nothing here is invented. */
export interface TourFacts {
  appName: string;
  profile: string;
  agents: number;
  videosMade: number;
  videosBefore: number;
  trends: number;
  formats: number;
  hooks: number;
  passed: number;
  presenters: number;
  picked: number;
  variants: number;
  ready: number;
  queued: number;
  posted: number;
  tests: number;
  winners: number;
  waiting: number;
  spendMoved: number;
  sandbox: boolean;
  /** " (simulated)" and similar, empty when the figure is real. Captions put these right after the number. */
  testsTag: string;
  winnersTag: string;
  spendText: string;
  postsTag: string;
  weekRange: string;
}

export function tourFacts(s: MapSnapshot, appName: string): TourFacts {
  const week = weekStats(s);
  const tag = (t: string | null) => (t ? ` (${t})` : "");
  const plats = platformSummaries(s.videoCounts);
  const sum = (k: "ready" | "queued" | "posted") => plats.reduce((n, p) => n + p[k], 0);
  return {
    appName,
    profile: s.profile.name,
    agents: totalAgents(s.agents),
    videosMade: week.videosMade,
    videosBefore: Math.min(week.videosMade, s.week.finishedBefore),
    trends: s.trends.length,
    formats: s.trends.filter((t) => t.kind === "format").length,
    hooks: s.hooks.length,
    passed: s.hooks.filter((h) => h.claimsStatus === "passed").length,
    presenters: s.presenters.length,
    picked: s.presenters.filter((p) => p.picked).length,
    variants: s.variantSet?.variants.length ?? 0,
    ready: sum("ready"),
    queued: sum("queued"),
    posted: sum("posted"),
    tests: week.hooksTested,
    winners: week.winners,
    waiting: s.approvals.filter((a) => !a.snoozed).length,
    spendMoved: week.spendMoved,
    sandbox: s.mode === "sandbox",
    testsTag: tag(simulatedTag(week.hooksTested, week.hooksSimulated)),
    winnersTag: tag(simulatedTag(week.winners, week.winnersSimulated)),
    spendText: spendLines(week.spend).map((l) => (l.tag ? `${l.text}, ${l.tag}` : l.text)).join("; "),
    postsTag: s.mode === "sandbox" ? " (sandbox: not posted)" : "",
    weekRange: formatWindow(s.window),
  };
}

/** True when the beat has nothing real to show. */
export function tourBeatEmpty(beat: string, f: TourFacts): boolean {
  switch (beat) {
    case "open":
    case "finished":
      return f.videosMade === 0;
    case "trends":
      return f.trends === 0;
    case "scripts":
      return f.hooks === 0;
    case "creators":
      return f.presenters === 0;
    case "variants":
      return f.variants === 0;
    case "publishing":
      return f.ready + f.queued + f.posted === 0;
    case "testing":
      return f.tests === 0;
    case "approve":
      return f.waiting === 0;
    default:
      return false;
  }
}
