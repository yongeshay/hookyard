import { describe, expect, it } from "vitest";
import { DEPARTMENTS } from "./catalog";
import { demoRecords, createDemoProvider } from "./demo";
import {
  applyDecisions,
  countVideos,
  emptySnapshot,
  finishedVideos,
  spendLines,
  platformSummaries,
  summarizeDepartments,
  summarizeTests,
  totalAgents,
  weekStats,
} from "./derive";
import { createPostgresProvider } from "./postgres";
import { getDataProvider, loadBootData } from "./index";

const PROFILES = ["fernlight", "kettlebrook"];

describe.each(PROFILES)("demo data for %s", (id) => {
  const { snapshot, variants, posts, tests } = demoRecords(id);

  it("per-platform counts are organic posts: one per account per base video, about 3 accounts per platform", () => {
    const platforms = platformSummaries(snapshot.videoCounts);
    expect(platforms.reduce((n, p) => n + p.total, 0)).toBe(posts.length);
    expect(posts.length).toBe(snapshot.week.baseVideos * 9);
    for (const p of platforms) expect(p.total).toBe(snapshot.week.baseVideos * 3);
    const keys = posts.map((p) => `${p.account}|${p.baseId}`);
    expect(new Set(keys).size).toBe(keys.length);
    expect(new Set(posts.map((p) => p.account)).size).toBe(9);
  });

  it("videos made = base videos + variants, defined once", () => {
    const week = weekStats(snapshot);
    expect(week.videosMade).toBe(snapshot.week.baseVideos + variants.length);
    expect(week.videosMade).toBe(finishedVideos(snapshot.week));
  });

  it("the roster is the engine's 23 named agents, one per role", () => {
    expect(snapshot.agents).toHaveLength(23);
    expect(new Set(snapshot.agents.map((a) => a.role)).size).toBe(23);
    expect(snapshot.agents.every((a) => a.name === a.role)).toBe(true);
  });

  it("department agent counts equal the listed agents", () => {
    const depts = summarizeDepartments(snapshot.agents);
    expect(depts).toHaveLength(DEPARTMENTS.length);
    for (const d of depts) {
      expect(d.agentCount).toBe(snapshot.agents.filter((a) => a.departmentId === d.id).length);
      expect(d.roles.reduce((n, r) => n + r.count, 0)).toBe(d.agentCount);
    }
    expect(depts.reduce((n, d) => n + d.agentCount, 0)).toBe(totalAgents(snapshot.agents));
  });

  it("every department lists its named agents, including the Claims checker", () => {
    const depts = summarizeDepartments(snapshot.agents);
    for (const d of DEPARTMENTS) {
      const s = depts.find((x) => x.id === d.id)!;
      expect(s.roles.map((r) => r.role)).toEqual(d.roles);
    }
  });

  it("week stats are computed from records, and every ad stat is flagged simulated", () => {
    const summary = summarizeTests(tests);
    expect(snapshot.testSummary).toEqual(summary);
    const week = weekStats(snapshot);
    expect(week.hooksTested).toBe(tests.length);
    expect(week.winners).toBe(tests.filter((t) => t.state === "winner").length);
    expect(week.hooksSimulated).toBe(week.hooksTested);
    expect(week.winnersSimulated).toBe(week.winners);
    expect(tests.every((t) => t.isSimulated)).toBe(true);
    expect(snapshot.videoCounts).toEqual(countVideos(posts));
    // the 20 variants of each released base go to ad tests
    expect(tests.length).toBe((snapshot.week.baseVideos - 2) * 20);
  });

  it("spend is per day and sandbox-labelled", () => {
    const lines = spendLines(weekStats(snapshot).spend);
    expect(lines).toHaveLength(1);
    expect(lines[0].tag).toBe("sandbox: not spent");
    expect(lines[0].text).toMatch(/a day approved$/);
    expect(snapshot.budgetMoves.every((m) => m.sandbox && m.unit === "usd per day")).toBe(true);
  });

  it("every base video has 20 hook variants and all content is flagged demo", () => {
    expect(variants.length).toBe(snapshot.week.baseVideos * 20);
    expect(snapshot.variantSet?.variants.map((v) => v.hookLetter).join("")).toBe("ABCDEFGHIJKLMNOPQRST");
    const all = [...snapshot.agents, ...snapshot.log, ...snapshot.hooks, ...snapshot.trends, ...snapshot.presenters, ...snapshot.approvals, ...tests];
    expect(all.every((x) => x.isDemo)).toBe(true);
    expect(snapshot.profile.isDemo).toBe(true);
  });

  it("describes trends as the built-in list and music as off, never as a live scan", () => {
    expect(snapshot.trends).toHaveLength(40);
    expect(snapshot.trends.every((t) => t.seed && t.metricValue === null && t.source === "seed")).toBe(true);
    const text = JSON.stringify([snapshot.trends, snapshot.log, snapshot.approvals]).toLowerCase();
    for (const bad of ["scanned 200", "sampled today", "royalty-free", "public trend pages", "top posts"]) expect(text).not.toContain(bad);
    expect(snapshot.week.musicOn).toBe(0);
    expect(snapshot.log.find((l) => l.agentName === "Music matcher")?.message).toBe("music off");
    expect(snapshot.profile.inputs.trends).toBe("builtin");
    expect(snapshot.presenters).toHaveLength(8);
  });

  it("scripts brief fans out to at most 50 hooks", () => {
    expect(snapshot.hooks.length).toBeGreaterThan(0);
    expect(snapshot.hooks.length).toBeLessThanOrEqual(50);
  });

  it("budget approval equals the sum of its winners' proposals and lists the ads it pauses", () => {
    const budget = snapshot.approvals.find((a) => a.kind === "budget")!;
    const sum = snapshot.proposalTests.reduce((n, t) => n + t.proposedIncrease, 0);
    expect(budget.amount).toBe(sum);
    expect(budget.testIds).toEqual(snapshot.proposalTests.map((t) => t.id));
    expect(budget.amountUnit).toBe("per_day");
    expect(budget.pauses).toHaveLength(3);
  });

  it("post approvals are organic posts only; the paid test is its own ad_test approval", () => {
    const post = snapshot.approvals.find((a) => a.kind === "post")!;
    expect(post.organicPosts).toBe(9);
    expect(post.adTest).toBeUndefined();
    expect(post.amount).toBe(0);
    const test = snapshot.approvals.find((a) => a.kind === "ad_test")!;
    expect(test.adTest).toMatchObject({ variants: 20, dailyUsdEach: 5, totalDailyUsd: 100, hours: 48, maxTotalUsd: 200 });
    expect(snapshot.approvals.some((a) => a.kind === "claims")).toBe(false); // the engine never creates one
  });

  it("approving flips log lines to done, queues ready posts and moves spend", () => {
    const decided = applyDecisions(snapshot, Object.fromEntries(snapshot.approvals.map((a) => [a.id, "approved" as const])));
    expect(decided.log.every((l) => l.status !== "waiting")).toBe(true);
    expect(decided.agents.some((a) => a.state === "waiting")).toBe(false);
    expect(decided.approvals).toHaveLength(0);
    const before = weekStats(snapshot);
    const after = weekStats(decided);
    expect(after.videosMade).toBe(before.videosMade);
    expect(platformSummaries(decided.videoCounts).every((p) => p.ready === 0)).toBe(true);
    const budget = snapshot.approvals.find((a) => a.kind === "budget")!;
    expect(after.spend.sandboxPerDay).toBe(before.spend.sandboxPerDay + budget.amount);
  });

  it("is deterministic", async () => {
    const a = await createDemoProvider().getMapSnapshot(id);
    const b = await createDemoProvider().getMapSnapshot(id);
    expect(a).toEqual(b);
  });
});

describe("providers", () => {
  it("defaults to the demo provider", async () => {
    const boot = await loadBootData(getDataProvider({}));
    expect(boot.provider).toBe("demo");
    expect(boot.status).toBe("ok");
    expect(boot.access).toEqual({ gated: false, readOnly: false, canWrite: true });
    expect(Object.keys(boot.snapshots)).toEqual(PROFILES);
  });

  it("postgres provider without DATABASE_URL refuses instead of faking data", async () => {
    const p = createPostgresProvider({});
    expect(p.kind).toBe("postgres");
    await expect(p.listProfiles()).rejects.toThrow(/not configured/);
    const boot = await loadBootData(p);
    expect(boot.status).toBe("error");
    expect(boot.profiles).toEqual([]);
  });

  it("falls back to demo when the provider is asked for but there is no database", () => {
    expect(getDataProvider({ HOOKYARD_DATA_PROVIDER: "postgres" }).kind).toBe("demo");
  });

  it("an empty profile shows zeros, not sample numbers", () => {
    const { snapshot } = demoRecords("fernlight");
    const empty = emptySnapshot({ ...snapshot.profile, id: "new" }, snapshot.agents, snapshot);
    const week = weekStats(empty);
    expect(week).toMatchObject({ videosMade: 0, hooksTested: 0, winners: 0, spendMoved: 0 });
    expect(empty.agents.every((a) => a.state === "idle")).toBe(true);
  });
});

describe("approving one post batch", () => {
  it("moves only that batch's videos from ready to queued", async () => {
    const { applyDecisions, platformSummaries } = await import("./derive");
    const s = structuredClone(demoRecords("fernlight").snapshot);
    const post = s.approvals.find((a) => a.kind === "post")!;
    post.platformCounts = { tiktok: 2, reels: 1 };
    const before = platformSummaries(s.videoCounts);
    const after = platformSummaries(applyDecisions(s, { [post.id]: "approved" }).videoCounts);
    expect(after[0].ready).toBe(before[0].ready - 2);
    expect(after[0].queued).toBe(before[0].queued + 2);
    expect(after[1].ready).toBe(before[1].ready - 1);
    expect(after[2].ready).toBe(before[2].ready);
    expect(after.reduce((n, p) => n + p.total, 0)).toBe(before.reduce((n, p) => n + p.total, 0));
  });
});
