/**
 * Demo provider: deterministic, seeded sample data for a fictional brand.
 * This is the ONLY place sample numbers live. Every record is flagged isDemo.
 * Aggregates handed to the Map are computed from the full record sets with derive.ts.
 */
import { DEFAULT_SETTINGS, DEPARTMENTS, HOOK_LETTERS, PLATFORMS } from "./catalog";
import { approvalAmount, countVideos, emptyFigures, profileFromInput, summarizeTests } from "./derive";
import { weekWindow } from "./week";
import { DEMO_SANDBOX } from "./sandbox";
import type {
  AdTest,
  Agent,
  Approval,
  BrandProfile,
  BudgetMove,
  DataProvider,
  Hook,
  LogEntry,
  MapSnapshot,
  NewProfileInput,
  Platform,
  PeriodFigures,
  Presenter,
  SystemStatus,
  TrendItem,
  TrendKind,
  VideoStatus,
  VideoTile,
  VoiceCast,
  WhiteLabelSettings,
} from "./types";

/* ---------- seeded randomness ---------- */

export function hashString(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

export function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

type Rng = () => number;
const int = (r: Rng, min: number, max: number) => Math.floor(r() * (max - min + 1)) + min;
/** n items spread evenly through a sorted list. */
const spread = <T,>(xs: T[], n: number): T[] =>
  Array.from({ length: Math.min(n, xs.length) }, (_, i) => xs[Math.floor((i * xs.length) / Math.min(n, xs.length))]);
const pick = <T,>(r: Rng, xs: readonly T[]): T => xs[Math.floor(r() * xs.length)];

/* ---------- demo clock (fixed, so output is deterministic) ---------- */

export const DEMO_NOW = Date.parse("2026-12-10T09:42:00Z");
const WEEK_START = Date.parse("2026-12-07T00:00:00Z");
const iso = (ms: number) => new Date(ms).toISOString();

/* ---------- fictional demo brands ---------- */

interface DemoBrand {
  profile: BrandProfile;
  noun: string;
  shortClaims: string[];
  unapproved: string[];
  categories: string[];
  trendSpace: string;
  baseVideos: number;
}

const BRANDS: DemoBrand[] = [
  {
    profile: {
      id: "fernlight",
      name: "Fernlight Supply Co.",
      product: "Fernlight Trail Flask",
      brief:
        "Launch the Fernlight Trail Flask, a 750 ml insulated steel bottle for day hikes and commutes. Show the cold-hold test, the lid and the cup-holder fit. Fictional demo brand.",
      productUrl: "https://example.com/fernlight/trail-flask",
      voiceNotes: "Plain, outdoorsy, a little dry. Short sentences. No hype words.",
      allowedClaims: [
        "Keeps drinks cold for 24 hours (lab test on file)",
        "Dishwasher-safe lid",
        "Fits standard cup holders",
        "Lifetime warranty on the steel body",
      ],
      inputs: {
        brief: "connected",
        product: "connected",
        pastAds: "missing",
        trends: "builtin",
        reviews: "missing",
        voice: "connected",
        library: "missing",
        adAccount: "missing",
      },
      inputNotes: { trends: "built-in list, not live" },
      hasBrandKit: true,
      timeZone: "UTC",
      createdAt: "2026-12-01T10:00:00Z",
      isDemo: true,
    },
    noun: "trail flask",
    shortClaims: [
      "cold for 24 hours",
      "a dishwasher-safe lid",
      "it fits standard cup holders",
      "a lifetime warranty on the steel body",
    ],
    unapproved: ["leak-proof in any bag", "the best flask on the market"],
    categories: ["Proof demo", "Side by side", "Spec breakdown", "Packing list", "Unboxing", "Myth vs fact", "Gift idea", "Day out"],
    trendSpace: "outdoor gear",
    baseVideos: 62,
  },
  {
    profile: {
      id: "kettlebrook",
      name: "Kettlebrook Paper",
      product: "Kettlebrook Daily Planner",
      brief:
        "Show the Kettlebrook Daily Planner: undated pages, lay-flat binding and heavy paper. Aim at students and desk workers starting a new term. Fictional demo brand.",
      productUrl: "https://example.com/kettlebrook/daily-planner",
      voiceNotes: "Friendly and tidy. Desk-level shots. Avoid productivity promises.",
      allowedClaims: [
        "Undated pages, start any month",
        "Lay-flat binding",
        "120 gsm paper that resists ink bleed",
        "Recycled cover board",
      ],
      inputs: {
        brief: "connected",
        product: "connected",
        pastAds: "missing",
        trends: "builtin",
        reviews: "connected",
        voice: "connected",
        library: "missing",
        adAccount: "missing",
      },
      inputNotes: { trends: "built-in list, not live", reviews: "from the demo brand kit" },
      hasBrandKit: true,
      timeZone: "UTC",
      createdAt: "2026-12-03T14:30:00Z",
      isDemo: true,
    },
    noun: "planner",
    shortClaims: [
      "undated pages, so it starts any month",
      "a lay-flat binding",
      "120 gsm paper that resists ink bleed",
      "a recycled cover board",
    ],
    unapproved: ["proven to make you more productive", "the last planner you will ever need"],
    categories: ["Desk tour", "Flip-through", "Spec breakdown", "Side by side", "Unboxing", "Myth vs fact", "Gift idea", "Term prep"],
    trendSpace: "stationery",
    baseVideos: 38,
  },
];

/* ---------- hooks: presenter voice, no testimonials, no health claims ---------- */

const HOOK_TEMPLATES: { angle: string; lines: string[] }[] = [
  {
    angle: "Proof demo",
    lines: [
      "Watch this: {c}. Here is the test, start to finish.",
      "Here is {p} put through the same test three times.",
      "One timer, one {n}, and a straight answer: {c}.",
      "This is what '{c}' looks like on camera.",
      "Before the claim, the test. Here is {p}.",
    ],
  },
  {
    angle: "Problem first",
    lines: [
      "If your {n} lets you down by lunch, watch this.",
      "Three things that go wrong with most {n}s, and how {p} handles them.",
      "The most common {n} complaint, answered in 20 seconds.",
      "Stop guessing which {n} to buy. Here is a checklist.",
      "Here is why {p} is {u}.",
    ],
  },
  {
    angle: "Spec breakdown",
    lines: [
      "Every spec on {p}, explained in plain words.",
      "What the numbers on the box actually mean.",
      "{p}: the three specs worth knowing.",
      "Here is what is inside {p}, piece by piece.",
      "Spec sheet, read out loud: {c}.",
    ],
  },
  {
    angle: "Myth vs fact",
    lines: [
      "Myth or fact: a {n} cannot do it all. Let us check.",
      "Two {n} myths, tested on {p}.",
      "You have heard this about {n}s. Here is what the test says.",
      "Myth or fact: {p} is {u}.",
      "Fact check, one take: {c}.",
    ],
  },
  {
    angle: "Side by side",
    lines: [
      "{p} next to a plain {n}. Same test.",
      "Side by side, no edits: {p} versus the usual.",
      "Split screen: what changes with {p}.",
      "Two {n}s, one shelf, one fair comparison.",
      "Same day, same bag, two {n}s.",
    ],
  },
  {
    angle: "Unboxing",
    lines: [
      "Here is everything that comes in the {p} box.",
      "Unboxing {p}: no music, just the parts.",
      "First look at {p}: what is in the box and why.",
      "Opening {p} and checking each part.",
      "What you get for the price, laid out on a table.",
    ],
  },
  {
    angle: "Routine",
    lines: [
      "Packing for a day out? Here is where {p} fits.",
      "A full day, one {n}: here is the routine.",
      "Five things on the list, and {p} is one.",
      "Here is a packing list that starts with {p}.",
      "Morning to night with {p}, in 25 seconds.",
    ],
  },
  {
    angle: "Gift angle",
    lines: [
      "Need a gift on a budget? Here is {p}.",
      "Three reasons {p} works as a gift.",
      "Gift guide, one pick: {p}.",
      "Here is a gift that gets used every day.",
      "Last-minute gift? {p}, explained in 15 seconds.",
    ],
  },
  {
    angle: "Before you buy",
    lines: [
      "Before you buy a {n}, check these three things.",
      "Watch this before choosing a {n}.",
      "Questions to ask any {n}, answered for {p}.",
      "Here is who {p} is for, and who it is not for.",
      "The fine print, read out: {c}.",
    ],
  },
  {
    angle: "Quick tip",
    lines: [
      "One tip that makes any {n} work better.",
      "The 10-second test for a {n}.",
      "Here is the setting most people skip on {p}.",
      "A quick way to check {c}.",
      "Three small things {p} gets right.",
    ],
  },
];

/* ---------- trends ---------- */

const TREND_TITLES: Record<Exclude<TrendKind, "ad">, string[]> = {
  format: [
    "Split-screen side-by-side test",
    "Silent demo with burned-in captions",
    "Countdown: three reasons",
    "One-take spec read",
    "Desk-level close-up unboxing",
    "Timer overlay endurance test",
    "Flat-lay packing list",
    "Explainer over the product page",
    "Reply to a comment question",
    "Drawer reveal before and after",
    "Point-of-view checklist",
    "'Let us test that' response",
    "Slow push-in hero shot",
    "Text-wall myth buster",
    "Day-out montage with map pins",
    "Three-shot rhythm cut",
  ],
  hook: [
    "Watch this before you buy a …",
    "What the spec actually means",
    "Same test, three times",
    "Is it worth it? Let us check",
    "Three things to look for in …",
    "If you own a …, stop scrolling",
    "The 10-second test",
    "One shelf, two picks",
    "Fact check in one take",
    "Here is the fine print",
    "The checklist to use",
    "Gift guide, one pick",
    "What is in the box",
    "Who this is not for",
  ],
  sound: [
    "Lo-fi clap loop",
    "Upbeat ukulele bed",
    "Minimal tick-tock timer",
    "Soft synth pad",
    "Acoustic strum, 92 bpm",
    "Clean drum break",
    "Whistle melody loop",
    "Ambient room tone",
    "Bass pulse, 120 bpm",
    "Bright piano stabs",
  ],
};

/* ---------- presenters (synthetic, generated placeholders) ---------- */

const DELIVERIES = [
  "Calm, steady delivery",
  "Upbeat, quick pace",
  "Dry humour, deadpan",
  "Warm explainer tone",
  "Crisp newsreader style",
  "Playful, high energy",
];
const SETS = [
  "kitchen counter set",
  "outdoor trail set",
  "studio desk",
  "bright loft",
  "workshop bench",
  "bookshelf backdrop",
];

/* ---------- builders ---------- */

/** The engine has exactly one worker per named role (23 in all); the demo roster is the same 23. */
function buildRoster(brand: DemoBrand): Agent[] {
  const agents: Agent[] = [];
  for (const d of DEPARTMENTS) {
    for (const role of d.roles) {
      agents.push({
        id: `${brand.profile.id}-${d.id}-${role.toLowerCase().replace(/[^a-z]+/g, "-")}`,
        departmentId: d.id,
        role,
        name: role,
        state: "idle",
        isDemo: true,
      });
    }
  }
  return agents;
}

function fill(t: string, brand: DemoBrand, r: Rng): { text: string; flagged: string | null; claim: string } {
  const claim = pick(r, brand.shortClaims);
  const unapproved = pick(r, brand.unapproved);
  const flagged = t.includes("{u}") ? unapproved : null;
  const text = t
    .replaceAll("{p}", brand.profile.product)
    .replaceAll("{n}", brand.noun)
    .replaceAll("{c}", claim)
    .replaceAll("{u}", unapproved);
  return { text: text.charAt(0).toUpperCase() + text.slice(1), flagged, claim };
}

function buildHooks(brand: DemoBrand, r: Rng, briefId: string): Hook[] {
  const hooks: Hook[] = [];
  let index = 1;
  for (const group of HOOK_TEMPLATES) {
    for (const line of group.lines) {
      const { text, flagged, claim } = fill(line, brand, r);
      hooks.push({
        id: `${brand.profile.id}-h-${String(index).padStart(2, "0")}`,
        briefId,
        index,
        angle: group.angle,
        text,
        script: [
          `Hook (0-3 s): ${text}`,
          `Body: presenter on set shows ${brand.profile.product} close up and walks through the point in plain words.`,
          `Proof: on-screen caption states ${flagged ? "the claim under review" : claim}, matching the allowed claims list.`,
          "Close: full specs on the product page. AI-generated presenter label stays on screen.",
        ].join("\n"),
        claimsStatus: flagged ? "flagged" : "passed",
        claimsNote: flagged
          ? `Held back by the Claims checker: "${flagged}" is not on the allowed claims list.`
          : "Checked against the allowed claims list. Every claim matches.",
        isDemo: true,
      });
      index++;
    }
  }
  return hooks;
}

/**
 * Trends as the engine has them without a live key: the built-in seed list. No numbers, no "sampled today", no
 * claim of scanning posts; each row says it is a built-in list entry.
 */
function buildTrends(brand: DemoBrand): TrendItem[] {
  const items: TrendItem[] = [];
  (Object.keys(TREND_TITLES) as Exclude<TrendKind, "ad">[]).forEach((kind) => {
    TREND_TITLES[kind].forEach((title, i) => {
      items.push({
        id: `${brand.profile.id}-t-${kind}-${i + 1}`,
        kind,
        title,
        evidence: "Built-in list entry: a hand-written format or hook structure, not live data.",
        metricLabel: null,
        metricValue: null,
        change: null,
        sampleSize: null,
        source: "seed",
        evidenceUrl: null,
        seed: true,
        isDemo: true,
      });
    });
  });
  return items;
}

/** The engine's presenter gallery has 8 faces. */
function buildPresenters(brand: DemoBrand, r: Rng): Presenter[] {
  return Array.from({ length: 8 }, (_, i) => {
    const n = String(i + 1).padStart(2, "0");
    return {
      id: `${brand.profile.id}-p-${n}`,
      label: `Avatar ${n}`,
      description: `${pick(r, DELIVERIES)}; ${pick(r, SETS)}. Synthetic presenter.`,
      hue: int(r, 0, 359),
      initials: `A${n}`,
      picked: i === 2 || i === 5,
      isDemo: true,
    };
  });
}

/** One variant of a base video (Hook A..T). */
interface DemoVariant {
  id: string;
  baseId: string;
  baseIndex: number;
  hookLetter: string;
  category: string;
  presenterId: string;
  hookId: string;
  createdAt: string;
  hue: number;
}

/** One organic post: one variant per account per base video. */
interface DemoPost {
  variantId: string;
  baseId: string;
  platform: Platform;
  account: string;
  status: VideoStatus;
}

interface Built {
  snapshot: MapSnapshot;
  variants: DemoVariant[];
  posts: DemoPost[];
  tests: AdTest[];
}

const ACCOUNTS_PER_PLATFORM = 3;
const TEST_DAILY_USD = 5;
const BOOST_USD = 10;
const TEST_HOURS = 48;

function buildBrand(brand: DemoBrand): Built {
  const p = brand.profile;
  const r = mulberry32(hashString(p.id));

  const agents = buildRoster(brand);
  const briefId = `${p.id}-brief-1`;
  const hooks = buildHooks(brand, r, briefId);
  const trends = buildTrends(brand);
  const presenters = buildPresenters(brand, r);
  const picked = presenters.filter((x) => x.picked);
  const approvedHooks = hooks.filter((h) => h.claimsStatus === "passed");

  // Base videos spread across the week; each has 20 variants (Hook A..T).
  const variants: DemoVariant[] = [];
  const span = DEMO_NOW - WEEK_START;
  const basePresenter: string[] = [];
  for (let b = 0; b < brand.baseVideos; b++) {
    const baseId = `b-${String(b + 1).padStart(3, "0")}`;
    const category = pick(r, brand.categories);
    const presenter = pick(r, picked);
    const baseTime = WEEK_START + Math.floor((span * (b + 0.5)) / brand.baseVideos);
    basePresenter.push(presenter.id);
    const hue = int(r, 0, 359);
    HOOK_LETTERS.forEach((letter, li) => {
      variants.push({
        id: `v-${String(b * 20 + li + 1).padStart(3, "0")}`,
        baseId,
        baseIndex: b,
        hookLetter: letter,
        category,
        presenterId: presenter.id,
        hookId: approvedHooks[(b * 7 + li) % approvedHooks.length].id,
        createdAt: iso(baseTime + li * 60_000),
        hue: (hue + li * 9) % 360,
      });
    });
  }
  const lastBase = brand.baseVideos - 1;
  const waitingBases = new Set([lastBase, lastBase - 1]); // the two newest wait for your approval before posting
  const budgetBase = lastBase - 2; // newest base with ad-test results: its winners want more budget

  // Organic posts: ACCOUNTS_PER_PLATFORM accounts per platform, one variant per account per base video.
  const accounts: { platform: Platform; handle: string }[] = PLATFORMS.flatMap((pl) =>
    Array.from({ length: ACCOUNTS_PER_PLATFORM }, (_, i) => ({ platform: pl.id, handle: `demo-${pl.id}-${i + 1}` })),
  );
  const posts: DemoPost[] = [];
  for (let b = 0; b < brand.baseVideos; b++) {
    accounts.forEach((acct, ai) => {
      const v = variants[b * 20 + ((b * 3 + ai) % 20)];
      posts.push({ variantId: v.id, baseId: v.baseId, platform: acct.platform, account: acct.handle, status: waitingBases.has(b) ? "ready" : "queued" });
    });
  }

  // Ad tests: every variant of a released base video goes to a paid test. All stats are simulated (sandbox).
  // Per base the simulation ends 3 winners, 14 testing, 3 paused.
  const tests: AdTest[] = [];
  const tilesBy = new Map<string, VideoTile>();
  const scriptOf = (hookId: string) => hooks.find((h) => h.id === hookId)?.script ?? null;
  const toTile = (v: DemoVariant): VideoTile => {
    const post = posts.find((x) => x.variantId === v.id);
    return {
      id: v.id,
      baseId: v.baseId,
      hookLetter: v.hookLetter,
      category: v.category,
      platform: post?.platform ?? null,
      status: post?.status ?? (waitingBases.has(v.baseIndex) ? "ready" : "queued"),
      hue: v.hue,
      presenterId: v.presenterId,
      hookId: v.hookId,
      // Demo records have no rendered files and no gate reports: the placeholder tile is shown.
      mediaUrl: null,
      aiLabel: true,
      gatesOk: null,
      gates: [],
      script: scriptOf(v.hookId),
      isDemo: true,
    };
  };
  for (const v of variants) tilesBy.set(v.id, toTile(v));
  const pausedOfBudget: { testId: string; variant: string; fromUsd: number }[] = [];
  const winnersOfBudget: AdTest[] = [];
  for (let b = 0; b < brand.baseVideos; b++) {
    if (waitingBases.has(b)) continue;
    const mine = variants.slice(b * 20, b * 20 + 20);
    const order = [...mine.keys()].sort(() => r() - 0.5);
    const roles = new Map<number, AdTest["state"]>();
    order.forEach((idx, k) => roles.set(idx, k < 3 ? "winner" : k < 6 ? "paused" : "testing"));
    mine.forEach((v, li) => {
      const state = roles.get(li)!;
      const hold = state === "winner" ? 0.52 + r() * 0.2 : state === "testing" ? 0.28 + r() * 0.24 : 0.12 + r() * 0.16;
      const ctr = state === "winner" ? 0.021 + r() * 0.018 : state === "testing" ? 0.008 + r() * 0.012 : 0.002 + r() * 0.006;
      const proposalOpen = b === budgetBase;
      const budget = state === "winner" && !proposalOpen ? TEST_DAILY_USD + BOOST_USD : state === "paused" && !proposalOpen ? 0 : TEST_DAILY_USD;
      const t: AdTest = {
        id: `${p.id}-ad-${v.id}`,
        videoId: v.id,
        hookId: v.hookId,
        platform: "reels", // the paid test runs on Meta ads, placed on Reels
        hold3s: Math.round(hold * 1000) / 1000,
        ctr: Math.round(ctr * 10000) / 10000,
        budget,
        state,
        proposedIncrease: 0,
        isDemo: true,
        isSimulated: true,
      };
      tests.push(t);
      if (proposalOpen && state === "winner") winnersOfBudget.push(t);
      if (proposalOpen && state === "paused") pausedOfBudget.push({ testId: t.id, variant: v.hookLetter, fromUsd: budget });
    });
  }
  winnersOfBudget.sort((a, b2) => b2.hold3s - a.hold3s);
  winnersOfBudget.forEach((t) => {
    t.proposedIncrease = BOOST_USD;
    t.video = tilesBy.get(t.videoId);
  });
  const proposalTests = winnersOfBudget;

  const winnersSorted = tests.filter((t) => t.state === "winner").sort((a, b2) => b2.hold3s - a.hold3s);
  const testRows = [
    ...winnersSorted.slice(0, 4),
    ...spread(tests.filter((t) => t.state === "testing").sort((a, b2) => b2.hold3s - a.hold3s), 5),
    ...tests.filter((t) => t.state === "paused").slice(0, 3),
  ];

  const budgetAgent = agents.find((a) => a.role === "Budget mover")!;
  const scheduler = agents.find((a) => a.role === "Scheduler")!;
  const postByBase = (b: number) => posts.filter((x) => x.baseId === `b-${String(b + 1).padStart(3, "0")}`);
  const adCap = 20 * TEST_DAILY_USD * (TEST_HOURS / 24);
  const postApproval = (b: number, minsAgo: number): Approval => {
    const mine = postByBase(b);
    const counts: Partial<Record<Platform, number>> = {};
    for (const x of mine) counts[x.platform] = (counts[x.platform] ?? 0) + 1;
    return {
      id: `${p.id}-ap-post-${b + 1}`,
      kind: "post",
      departmentId: "publishing",
      createdAt: iso(DEMO_NOW - minsAgo * 60_000),
      agentIds: [scheduler.id],
      testIds: [],
      videoCount: 20,
      hookIds: [],
      amount: 0,
      organicPosts: mine.length,
      platformCounts: counts,
      givenInSandbox: null,
      isDemo: true,
    };
  };
  // The paid test is its own approval (engine kind ad_test), never bundled with the post batch.
  const adTestApproval = (b: number, minsAgo: number): Approval => ({
    id: `${p.id}-ap-adtest-${b + 1}`,
    kind: "ad_test",
    departmentId: "publishing",
    createdAt: iso(DEMO_NOW - minsAgo * 60_000),
    agentIds: [scheduler.id],
    testIds: [],
    videoCount: 20,
    hookIds: [],
    amount: adCap,
    amountUnit: "total",
    adTest: { variants: 20, dailyUsdEach: TEST_DAILY_USD, totalDailyUsd: 20 * TEST_DAILY_USD, hours: TEST_HOURS, maxTotalUsd: adCap },
    givenInSandbox: null,
    isDemo: true,
  });
  const budgetApproval: Approval = {
    id: `${p.id}-ap-budget`,
    kind: "budget",
    departmentId: "testing",
    createdAt: iso(DEMO_NOW - 12 * 60_000),
    agentIds: [budgetAgent.id],
    testIds: proposalTests.map((t) => t.id),
    videoCount: 0,
    hookIds: [],
    amount: approvalAmount(proposalTests),
    amountUnit: "per_day",
    unit: "per_day",
    pauses: pausedOfBudget,
    freesPerDay: pausedOfBudget.reduce((n, x) => n + x.fromUsd, 0),
    givenInSandbox: null,
    isSimulated: true,
    isDemo: true,
  };
  const approvals: Approval[] = [budgetApproval, adTestApproval(lastBase, 30), postApproval(lastBase, 31), postApproval(lastBase - 1, 33)];
  for (const ap of approvals) {
    for (const id of ap.agentIds) {
      const a = agents.find((x) => x.id === id);
      if (a) a.state = "waiting";
    }
  }

  // Earlier budget moves this week: approved in sandbox, USD per day, nothing spent.
  const budgetMoves: BudgetMove[] = [
    ...Array.from({ length: 3 }, (_, i) => ({
      id: `${p.id}-bm-${i + 1}`,
      amount: 3 * BOOST_USD,
      unit: "usd per day",
      sandbox: true,
      at: iso(WEEK_START + (i + 1) * 17 * 3_600_000),
      status: "approved" as const,
      isDemo: true,
    })),
    {
      id: `bm-${budgetApproval.id}`,
      amount: budgetApproval.amount,
      unit: "usd per day",
      sandbox: true,
      at: budgetApproval.createdAt,
      status: "pending",
      isDemo: true,
    },
  ];

  // Agent log: the messages the engine's workers write, composed from the records above.
  const testSummary = summarizeTests(tests);
  const latestBase = variants[variants.length - 1].baseId;
  const formats = trends.filter((t) => t.kind === "format").length;
  const hookStructs = trends.filter((t) => t.kind === "hook").length;
  const passed = hooks.filter((h) => h.claimsStatus === "passed").length;
  const by = (role: string) => agents.find((a) => a.role === role)!;
  const line = (mins: number, role: string, message: string, status: LogEntry["status"], approvalId?: string): Omit<LogEntry, "id" | "isDemo"> => ({
    at: iso(DEMO_NOW - mins * 60_000),
    agentId: by(role).id,
    agentName: role,
    departmentId: DEPARTMENTS.find((d) => d.roles.includes(role))!.id,
    message,
    status,
    ...(approvalId ? { approvalId } : {}),
  });
  const lines: Omit<LogEntry, "id" | "isDemo">[] = [
    line(1, "Cutter", `Cutting base video ${latestBase}`, "running"),
    line(2, "Hook swapper", `Made 20 hook variants of ${latestBase}`, "done"),
    line(6, "Caption burner", "captions burned in, word error rate 0.021", "done"),
    line(8, "Music matcher", "music off", "done"),
    line(12, "Budget mover", `${proposalTests.length} winners want $${budgetApproval.amount} more ad spend`, "waiting", budgetApproval.id),
    line(19, "Winner picker", `${testSummary.winners} winners, ${testSummary.testing} testing, ${testSummary.paused} paused (simulated stats)`, "done"),
    line(21, "Hook tester", "20 variants under test (simulated stats, sandbox)", "done"),
    line(24, "Voice caster", `voice cast for presenter ${picked[0].label}`, "done"),
    line(25, "Read director", "read direction set: presenter voice, upbeat, direct; one take per line", "done"),
    line(26, "Pacing check", "25.1s read, 2.6 words/s, 61 word timings", "done"),
    line(28, "Lip sync check", `Checking lip sync on ${latestBase}`, "running"),
    line(31, "Scheduler", `${postByBase(lastBase).length} organic posts planned, one variant per account; waiting for your approval`, "waiting", approvals[1].id),
    line(33, "Scheduler", `${postByBase(lastBase - 1).length} organic posts planned, one variant per account; waiting for your approval`, "waiting", approvals[2].id),
    line(36, "Ad uploader", "sandbox: 20 ad creatives recorded, nothing uploaded", "done"),
    line(38, "Avatar caster", `presenter ${picked[0].label} cast`, "done"),
    line(40, "Set dresser", "set and background applied", "done"),
    line(41, "B-roll picker", "no product media in the brand kit, skipped", "done"),
    line(46, "Script writer", "7 scripts written, one per angle group", "done"),
    line(47, "Hook writer", `Wrote ${hooks.length} hooks from 1 brief`, "done"),
    line(54, "Claims checker", `${passed} of ${hooks.length} hooks passed; ${hooks.length - passed} held back`, "done"),
    line(63, "Format spotter", `${formats} formats`, "done"),
    line(64, "Hook miner", `${hookStructs} hook structures`, "done"),
    line(66, "Ad library reader", "no ad source active", "done"),
    line(71, "Trend scanner", `${trends.length} items from 1 sources (0 live, ${trends.length} seed library)`, "done"),
  ];
  const log: LogEntry[] = lines.map((l, i) => ({ ...l, id: `${p.id}-log-${i + 1}`, isDemo: true }));
  // Agent state follows the newest line of each agent: running means working.
  for (const a of agents) {
    if (a.state === "waiting") continue;
    const newest = log.filter((l) => l.agentName === a.role).sort((x, y) => y.at.localeCompare(x.at))[0];
    if (newest?.status === "running") a.state = "working";
  }

  const recentVideos = [...variants]
    .reverse()
    .filter((v) => v.hookLetter === "A" || v.hookLetter === "H")
    .slice(0, 36)
    .map((v) => tilesBy.get(v.id)!);

  const setVariants = variants.filter((v) => v.baseId === latestBase);
  const baseTile: VideoTile = {
    id: latestBase,
    baseId: latestBase,
    hookLetter: "base",
    category: setVariants[0].category,
    platform: null,
    status: "ready",
    hue: setVariants[0].hue,
    presenterId: setVariants[0].presenterId,
    hookId: setVariants[0].hookId,
    mediaUrl: null,
    aiLabel: true,
    gatesOk: null,
    gates: [],
    script: scriptOf(setVariants[0].hookId),
    isDemo: true,
  };

  const approvedMoves = budgetMoves.filter((m) => m.status === "approved");
  const week: PeriodFigures = {
    ...emptyFigures(),
    baseVideos: brand.baseVideos,
    variants: variants.length,
    finishedBefore: variants.length + brand.baseVideos - 21,
    adTests: tests.length,
    adTestsSimulated: tests.length,
    winners: testSummary.winners,
    winnersSimulated: testSummary.winners,
    spend: { realPerDay: 0, sandboxPerDay: approvedMoves.reduce((n, m) => n + m.amount, 0), unitlessUsd: 0, moves: approvedMoves.length },
    variantsPerBaseMin: 20,
    variantsPerBaseMax: 20,
    musicOn: 0,
  };

  // Voices: the engine casts one voice per presenter; demo ids are placeholders.
  const voice = picked.map((pr, i): VoiceCast => {
    const n = basePresenter.filter((x) => x === pr.id).length;
    return {
      presenterId: pr.id,
      presenterName: pr.label,
      voiceId: `demo-voice-${i + 1}`,
      voiceGroup: i % 2 === 0 ? "woman" : "man",
      tracks: n,
      seconds: 25.1,
      timed: n,
      isDemo: true,
    };
  });

  const snapshot: MapSnapshot = {
    provider: "demo",
    mode: "sandbox",
    isDemo: true,
    generatedAt: iso(DEMO_NOW),
    profile: p,
    agents,
    log,
    videoCounts: countVideos(posts),
    recentVideos,
    variantSet: { base: baseTile, variants: setVariants.map((v) => tilesBy.get(v.id)!) },
    window: weekWindow(DEMO_NOW, "UTC"),
    week,
    allTime: week,
    recentVideosAll: recentVideos,
    testHours: TEST_HOURS,
    voice,
    pipeline: null,
    sandboxState: DEMO_SANDBOX,
    trends,
    brief: {
      id: briefId,
      title: `${p.product}: launch brief`,
      summary: p.brief,
      isDemo: true,
    },
    hooks,
    presenters,
    testSummary,
    testRows,
    proposalTests,
    budgetMoves,
    approvals,
  };
  return { snapshot, variants, posts, tests };
}

const cache = new Map<string, Built>();

/** Full record sets for a demo profile (used by tests and snapshot building). */
export function demoRecords(profileId: string): Built {
  const hit = cache.get(profileId);
  if (hit) return hit;
  const brand = BRANDS.find((b) => b.profile.id === profileId);
  if (!brand) throw new Error(`Unknown demo profile: ${profileId}`);
  const built = buildBrand(brand);
  cache.set(profileId, built);
  return built;
}

export function createDemoProvider(): DataProvider {
  return {
    kind: "demo",
    async getSettings(): Promise<WhiteLabelSettings> {
      return { ...DEFAULT_SETTINGS };
    },
    async listProfiles() {
      return BRANDS.map((b) => b.profile);
    },
    async getMapSnapshot(profileId: string) {
      return structuredClone(demoRecords(profileId).snapshot);
    },
    async createProfile(input: NewProfileInput) {
      return profileFromInput(input, `demo-${hashString(input.name + input.brief).toString(36)}`, true);
    },
    async decideApproval() {
      // Demo mode keeps decisions in the browser's local state.
    },
    async saveSettings(settings) {
      return settings;
    },
    async getSystemStatus(): Promise<SystemStatus> {
      // Demo data has no engine behind it: only the sandbox switch is known.
      return demoSystemStatus();
    },
  };
}

export function demoSystemStatus(env: Record<string, string | undefined> = process.env): SystemStatus {
  const cap = Number(env.HOOKYARD_COST_CAP_USD ?? "0");
  return {
    sandbox: true,
    sandboxState: DEMO_SANDBOX,
    costCapUsd: Number.isFinite(cap) && cap >= 0 ? cap : 0,
    gpuSpendUsd: null,
    queueDepth: null,
    lastHeartbeat: null,
    weeklyCapacity: null,
  };
}
