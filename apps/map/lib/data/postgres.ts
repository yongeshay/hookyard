/**
 * Postgres data provider (server only). Implements the full DataProvider interface over the real schema
 * (db/migrations). Every figure on the Map is derived (derive.ts) from rows read here.
 *
 * Access rules live outside this file (lib/access.ts). The provider just honours two options:
 *   demoOnly: only is_demo profiles are visible (used while the app is read-only with no passcode)
 *   readOnly: every write throws
 */
import type postgres from "postgres";
import { DEFAULT_SETTINGS } from "./catalog";
import { approvalAmount, countVideos, emptyFigures, summarizeTests } from "./derive";
import { derivePipeline, START_JOB_TYPE, type JobRow } from "./pipeline";
import { resolveSandbox, sandboxOn, SANDBOX_SETTING_KEY } from "./sandbox";
import { DEFAULT_TIME_ZONE, validTimeZone, weekWindow } from "./week";
import { DataError, ProviderNotConfiguredError, getSql, type Sql } from "./db";
import {
  adTestTerms,
  agentId,
  approvalKindInfo,
  briefText,
  budgetDetails,
  budgetTerms,
  buildRoster,
  claimLines,
  hookItem,
  hookLetter,
  hueFor,
  inputFlags,
  isPlatform,
  logEntry,
  matchWaiting,
  num,
  payloadNum,
  payloadOf,
  postStatus,
  presenterItem,
  toIso,
  trendItem,
  type ApprovalRef,
  type AvatarRow,
  type HookRow,
  type LogRow,
  type TrendRow,
} from "./pg-map";
import { cleanProfileInput, cleanSettings, parseId, slugify } from "./validate";
import { firstSafeMediaUrl, parseGates } from "../media";
import type {
  AdTest,
  Approval,
  BrandProfile,
  BudgetMove,
  DataProvider,
  PeriodFigures,
  VoiceCast,
  Decision,
  MapSnapshot,
  NewProfileInput,
  Platform,
  PlatformAccount,
  RunMode,
  SandboxInfo,
  SystemStatus,
  VideoTile,
  WhiteLabelSettings,
} from "./types";

export { ProviderNotConfiguredError };

export interface PostgresProviderOptions {
  demoOnly?: boolean;
  readOnly?: boolean;
  /** Test isolation: run every statement in this schema. */
  schema?: string;
}

const SETTING_KEYS = ["app_name", "logo_text", "logo_mark", "accent", "theme", "tour_opening", "tour_closing"] as const;

/** cost_ledger slots that are GPU work (Modal): presenter footage, lip-sync, voice. */
const GPU_SLOTS = ["avatar", "voice", "gpu", "lipsync"];

/**
 * Optional columns, read from the catalogue and cached for a minute, so the Map works before and after the engine's
 * migrations: is_simulated (tables that have it). `approvals.given_in_sandbox` is no longer detected: migration 008 is
 * required, the database stamps it, and the Map only reads it.
 */
interface Features {
  simulated: Set<string>;
}
const featureCache = new Map<string, { at: number; features: Features }>();
/** Tests: forget the cached column list. */
export function clearSimulatedCache(): void {
  featureCache.clear();
}
async function schemaFeatures(sql: Sql, key: string): Promise<Features> {
  const hit = featureCache.get(key);
  if (hit && Date.now() - hit.at < 60_000) return hit.features;
  const rows = await sql<{ table_name: string; column_name: string }[]>`
    select table_name, column_name from information_schema.columns
    where table_schema = current_schema() and column_name = 'is_simulated'`;
  const features: Features = {
    simulated: new Set(rows.map((r) => r.table_name)),
  };
  featureCache.set(key, { at: Date.now(), features });
  return features;
}

export { sandboxOn };

interface ProfileRow {
  id: string;
  slug: string;
  name: string;
  allowed_claims: unknown;
  is_demo: boolean;
  created_at: Date;
  product_name: string | null;
  product_url: string | null;
  voice_notes: string | null;
  extra: unknown;
  has_kit: boolean;
  trend_sources: string[];
  ad_connected: boolean;
}

interface TileRow {
  id: string;
  video_id: string;
  label: string;
  hook_id: string | null;
  avatar_id: string | null;
  angle: string | null;
  platform: string | null;
  post_state: string | null;
  created_at: Date;
  storage_uri: string | null;
  meta: unknown;
  ai_label: boolean | null;
  gates: unknown;
  gates_ok: boolean | null;
  script: string | null;
  is_demo: boolean;
}

interface TestRow {
  id: string;
  variant_id: string;
  video_id: string;
  hook_id: string | null;
  platform: string;
  hold_3s: string | null;
  ctr: string | null;
  budget_usd: string;
  state: string;
  is_simulated: boolean;
}

function inputsOf(r: ProfileRow) {
  const f = inputFlags({
    extra: r.extra,
    productUrl: r.product_url,
    voiceNotes: r.voice_notes,
    trendSources: r.trend_sources ?? [],
    adAccountConnected: r.ad_connected,
  });
  return { inputs: f.inputs, inputNotes: f.notes };
}

function toProfile(r: ProfileRow): BrandProfile {
  const claims = Array.isArray(r.allowed_claims) ? r.allowed_claims.filter((c): c is string => typeof c === "string") : [];
  return {
    id: r.id,
    name: r.name,
    product: r.product_name ?? "",
    brief: briefText(r.extra),
    productUrl: r.product_url ?? "",
    voiceNotes: r.voice_notes ?? "",
    allowedClaims: claims,
    ...inputsOf(r),
    timeZone: validTimeZone((r.extra as { timezone?: unknown } | null)?.timezone) ?? DEFAULT_TIME_ZONE,
    hasBrandKit: r.has_kit,
    createdAt: toIso(r.created_at),
    isDemo: r.is_demo,
  };
}

function toTile(r: TileRow): VideoTile {
  const status = r.post_state ? (postStatus(r.post_state) ?? "ready") : "ready";
  return {
    id: r.id,
    baseId: r.video_id,
    hookLetter: hookLetter(r.label),
    category: r.angle ?? "Video",
    platform: r.platform && isPlatform(r.platform) ? r.platform : null,
    status,
    hue: hueFor(r.id),
    presenterId: r.avatar_id ?? "",
    hookId: r.hook_id ?? "",
    mediaUrl: firstSafeMediaUrl(metaField(r.meta, "public_url"), metaField(r.meta, "media_url"), r.storage_uri),
    aiLabel: r.ai_label !== false,
    gatesOk: r.gates_ok,
    gates: parseGates(r.gates),
    script: r.script,
    isDemo: r.is_demo,
  };
}

function metaField(meta: unknown, key: string): unknown {
  return meta && typeof meta === "object" && !Array.isArray(meta) ? (meta as Record<string, unknown>)[key] : undefined;
}

export function createPostgresProvider(
  env: Record<string, string | undefined> = process.env,
  opts: PostgresProviderOptions = {},
): DataProvider {
  const url = env.DATABASE_URL?.trim();
  const readOnly = Boolean(opts.readOnly);
  const demoOnly = Boolean(opts.demoOnly);

  /** The sandbox switch now: the global setting `sandbox_state` first, HOOKYARD_SANDBOX only when it is missing. */
  async function readSandbox(sql: Sql): Promise<SandboxInfo> {
    const [row] = await sql<{ value: unknown }[]>`select value from settings where profile_id is null and key = ${SANDBOX_SETTING_KEY}`;
    return resolveSandbox(row ? row.value : undefined, env);
  }

  const db = (): Sql => {
    if (!url) throw new ProviderNotConfiguredError("Postgres provider not configured: set DATABASE_URL.");
    return getSql(url, { schema: opts.schema });
  };
  const needWrite = () => {
    if (readOnly) throw new DataError("This Map is read-only. The owner has not set a passcode, so nothing can be saved.");
  };

  async function fetchProfiles(sql: Sql, id?: string): Promise<BrandProfile[]> {
    const rows = await sql<ProfileRow[]>`
      select p.id::text as id, p.slug, p.name, p.allowed_claims, p.is_demo, p.created_at,
             k.product_name, k.product_url, k.voice_notes, k.extra,
             (k.id is not null) as has_kit,
             coalesce((select array_agg(distinct t.source) from trends t where t.profile_id = p.id), '{}') as trend_sources,
             exists (select 1 from ad_accounts d where d.profile_id = p.id and d.status = 'connected') as ad_connected
      from profiles p
      left join lateral (select * from brand_kits b where b.profile_id = p.id order by b.id desc limit 1) k on true
      where ${demoOnly ? sql`p.is_demo` : sql`true`}
        ${id ? sql`and p.id = ${id}::bigint` : sql``}
      order by p.is_demo, p.id`;
    return rows.map(toProfile);
  }

  async function getSettings(): Promise<WhiteLabelSettings> {
    const sql = db();
    const rows = await sql<{ key: string; value: unknown }[]>`
      select key, value from settings where profile_id is null and key in ${sql([...SETTING_KEYS])}`;
    const m = new Map(rows.map((r) => [r.key, r.value]));
    const s = { ...DEFAULT_SETTINGS };
    const text = (k: string, max: number) => {
      const v = m.get(k);
      return typeof v === "string" && v.trim() && v.length <= max ? v : null;
    };
    s.appName = text("app_name", 60) ?? s.appName;
    s.logoText = text("logo_text", 60) ?? s.logoText;
    s.logoMark = text("logo_mark", 2) ?? s.logoMark;
    const accent = text("accent", 7);
    if (accent && /^#[0-9a-f]{6}$/i.test(accent)) s.accent = accent.toLowerCase();
    const theme = text("theme", 10);
    if (theme === "light" || theme === "dark" || theme === "system") s.theme = theme;
    const opening = text("tour_opening", 140);
    const closing = text("tour_closing", 140);
    if (opening) s.tourOpening = opening;
    if (closing) s.tourClosing = closing;
    return s;
  }

  async function saveSettings(settings: WhiteLabelSettings): Promise<WhiteLabelSettings> {
    needWrite();
    const clean = cleanSettings(settings);
    const sql = db();
    const pairs: [string, string][] = [
      ["app_name", clean.appName],
      ["logo_text", clean.logoText],
      ["logo_mark", clean.logoMark],
      ["accent", clean.accent],
      ["theme", clean.theme],
      ["tour_opening", clean.tourOpening ?? ""],
      ["tour_closing", clean.tourClosing ?? ""],
    ];
    await sql.begin(async (tx) => {
      for (const [key, value] of pairs) {
        await tx`
          insert into settings (profile_id, key, value) values (null, ${key}, ${tx.json(value)})
          on conflict (key) where profile_id is null
          do update set value = excluded.value, updated_at = now()`;
      }
    });
    return clean;
  }

  async function listProfiles(): Promise<BrandProfile[]> {
    return fetchProfiles(db());
  }

  async function getMapSnapshot(profileId: string): Promise<MapSnapshot> {
    const sql = db();
    const pid = parseId(profileId, "profile");
    const [profile] = await fetchProfiles(sql, pid);
    if (!profile) throw new DataError("Unknown profile.");
    const feat = await schemaFeatures(sql, `${opts.schema ?? ""}`);
    const testSim = feat.simulated.has("ad_tests") ? sql`t.is_simulated` : sql`false`;
    const sandboxState = await readSandbox(sql);
    const sandbox = sandboxState.on;
    const win = weekWindow(Date.now(), profile.timeZone);
    const hookTest = Number(env.HOOKYARD_TEST_HOURS);

    const [
      logRows,
      waitingRows,
      statusRows,
      approvalRows,
      postCounts,
      awaitingRows,
      recentTiles,
      latestVideo,
      trendRows,
      batch,
      avatarRows,
      testCounts,
      testRowsRaw,
      moveRows,
      awaitingPlat,
      weekFigures,
      allFigures,
      wallAll,
      voiceRows,
      jobRows,
      runningLog,
      hoursRow,
    ] = await Promise.all([
      sql<LogRow[]>`
        select id::text as id, ts, agent, department, message, status, is_demo
        from agent_log where profile_id = ${pid}::bigint order by ts desc, id desc limit 12`,
      sql<LogRow[]>`
        select id::text as id, ts, agent, department, message, status, is_demo
        from agent_log where profile_id = ${pid}::bigint and status = 'waiting_for_you'
        order by ts desc, id desc limit 60`,
      sql<{ agent: string; status: string }[]>`
        select distinct on (agent) agent, status
        from agent_log where profile_id = ${pid}::bigint order by agent, ts desc, id desc`,
      sql<(ApprovalRef & { payload: unknown; decided_at: Date | null; is_demo: boolean; given_in_sandbox: boolean | null })[]>`
        select id::text as id, kind, payload, state, created_at, decided_at, is_demo, given_in_sandbox
        from approvals where profile_id = ${pid}::bigint order by id desc limit 500`,
      sql<{ platform: string; state: string; n: number }[]>`
        select platform, state, count(*)::int as n from posts where profile_id = ${pid}::bigint group by 1, 2`,
      sql<{ video_id: string; n: number }[]>`
        select v.video_id::text as video_id, count(distinct v.id)::int as n
        from posts p join variants v on v.id = p.variant_id
        where p.profile_id = ${pid}::bigint and p.state = 'awaiting_approval' group by 1`,
      tiles(sql, pid, sql`and v.created_at >= ${win.start}::timestamptz and v.created_at < ${win.end}::timestamptz order by (v.label = 'Hook A') desc, v.id desc limit 36`),
      sql<{ video_id: string }[]>`
        select video_id::text as video_id from variants where profile_id = ${pid}::bigint order by id desc limit 1`,
      sql<TrendRow[]>`
        select id::text as id, kind, title, evidence_url, score, data, source, evidence, observed, is_demo
        from trends where profile_id = ${pid}::bigint
        order by score desc nulls last, id desc limit 200`,
      sql<HookRow[]>`
        select h.id::text as id, h.batch_key, h.text, h.angle, h.claims, h.status, h.reject_reasons, h.is_demo,
               (select s.body from scripts s where s.hook_id = h.id and s.status = 'approved' order by s.id limit 1) as script
        from hooks h
        where h.profile_id = ${pid}::bigint
          and h.batch_key = (select batch_key from hooks where profile_id = ${pid}::bigint order by id desc limit 1)
        order by h.id`,
      sql<AvatarRow[]>`
        select id::text as id, name, picked_by_user, meta, is_demo
        from avatars where profile_id = ${pid}::bigint order by id`,
      sql<{ state: string; n: number }[]>`
        select state, count(*)::int as n from ad_tests where profile_id = ${pid}::bigint group by 1`,
      sql<TestRow[]>`
        select x.id::text as id, x.variant_id::text as variant_id, v.video_id::text as video_id,
               v.hook_id::text as hook_id, x.platform, x.hold_3s, x.ctr, x.budget_usd, x.state, x.sim as is_simulated
        from (select t.*, ${testSim} as sim, row_number() over (partition by t.state order by t.hold_3s desc nulls last, t.id) as rn
              from ad_tests t where t.profile_id = ${pid}::bigint) x
        join variants v on v.id = x.variant_id
        where (x.state = 'winner' and x.rn <= 4) or (x.state = 'testing' and x.rn <= 5) or (x.state = 'paused' and x.rn <= 3)
        order by case x.state when 'winner' then 0 when 'testing' then 1 else 2 end, x.rn`,
      sql<{ id: string; amount_usd: string; created_at: Date; is_demo: boolean; sandbox: boolean; unit: string | null }[]>`
        select m.id::text as id, m.amount_usd, m.created_at, m.is_demo, m.sandbox, a.payload->>'unit' as unit
        from budget_moves m left join approvals a on a.id = m.approval_id
        where m.profile_id = ${pid}::bigint and m.status = 'approved' and m.created_at >= ${win.start}::timestamptz and m.created_at < ${win.end}::timestamptz
        order by m.created_at`,
      sql<{ video_id: string; platform: string; n: number }[]>`
        select v.video_id::text as video_id, p.platform, count(*)::int as n
        from posts p join variants v on v.id = p.variant_id
        where p.profile_id = ${pid}::bigint and p.state = 'awaiting_approval' group by 1, 2`,
      periodFigures(sql, pid, testSim, { from: win.start, to: win.end }),
      periodFigures(sql, pid, testSim, null),
      tiles(sql, pid, sql`order by (v.label = 'Hook A') desc, v.id desc limit 36`),
      sql<{ avatar_id: string | null; avatar_name: string | null; voice_id: string | null; voice_group: string | null; tracks: number; seconds: string | null; timed: number; is_demo: boolean }[]>`
        select a.id::text as avatar_id, a.name as avatar_name, vt.voice_id, a.meta->>'voice_group' as voice_group,
               count(distinct vt.id)::int as tracks, avg(vt.duration_s) as seconds,
               count(distinct vd.id) filter (where jsonb_typeof(vd.meta->'words') = 'array' and jsonb_array_length(vd.meta->'words') > 0)::int as timed,
               bool_and(vt.is_demo) as is_demo
        from voice_tracks vt
        left join videos vd on vd.voice_track_id = vt.id
        left join avatars a on a.id = vd.avatar_id
        where vt.profile_id = ${pid}::bigint
        group by a.id, a.name, vt.voice_id, a.meta->>'voice_group'
        order by a.name nulls last, vt.voice_id`,
      sql<(JobRow & { id: string })[]>`
        select id::text as id, type, status, coalesce(result->>'state', payload->>'state') as state_hint, last_error, updated_at
        from jobs
        where profile_id = ${pid}::bigint
          and (status not in ('done', 'dead')
               or id = (select max(id) from jobs where profile_id = ${pid}::bigint and type = ${START_JOB_TYPE}))
        order by id desc limit 50`,
      sql<{ department: string; ts: Date }[]>`
        select department, ts from agent_log where profile_id = ${pid}::bigint and status = 'running' order by ts desc, id desc limit 1`,
      sql<{ hours: string | null }[]>`
        select coalesce(payload->>'hours', payload->'ad_test'->>'hours') as hours from approvals
        where profile_id = ${pid}::bigint and kind in ('ad_test', 'post_batch')
          and coalesce(payload->>'hours', payload->'ad_test'->>'hours') is not null order by id desc limit 1`,
    ]);

    // Variants of the newest base video.
    const setVideoId = latestVideo[0]?.video_id;
    const setTiles = setVideoId
      ? await tiles(sql, pid, sql`and v.video_id = ${setVideoId}::bigint order by v.label`)
      : [];

    // Winners behind budget approvals (for the approve screen).
    const budgetVideoIds = Array.from(
      new Set(
        approvalRows
          .filter((a) => approvalKindInfo(a.kind)?.kind === "budget")
          .map((a) => payloadNum(payloadOf(a.payload), "video_id"))
          .filter((v): v is number => v !== null),
      ),
    );
    // M6 budget proposals name their winners (payload.winner_test_ids); older ones only name the video.
    const namedWinners = new Set<string>();
    for (const a of approvalRows) {
      if (approvalKindInfo(a.kind)?.kind !== "budget") continue;
      const ids = payloadOf(a.payload).winner_test_ids;
      if (Array.isArray(ids)) for (const id of ids) if (/^[1-9][0-9]{0,17}$/.test(String(id))) namedWinners.add(String(id));
    }
    const winnerRows = budgetVideoIds.length
      ? await sql<TestRow[]>`
          select t.id::text as id, t.variant_id::text as variant_id, v.video_id::text as video_id,
                 v.hook_id::text as hook_id, t.platform, t.hold_3s, t.ctr, t.budget_usd, t.state,
                 ${testSim} as is_simulated
          from ad_tests t join variants v on v.id = t.variant_id
          where t.profile_id = ${pid}::bigint and v.video_id = any(${budgetVideoIds}::bigint[])
            and (t.state = 'winner' or t.id = any(${[...namedWinners]}::bigint[]))
          order by t.hold_3s desc nulls last, t.id`
      : [];
    const winnersByVideo = new Map<string, TestRow[]>();
    for (const w of winnerRows) winnersByVideo.set(w.video_id, [...(winnersByVideo.get(w.video_id) ?? []), w]);
    const awaiting = new Map(awaitingRows.map((r) => [r.video_id, r.n]));
    const winnerTiles = winnerRows.length
      ? await tiles(sql, pid, sql`and v.id = any(${winnerRows.map((w) => w.variant_id)}::bigint[])`)
      : [];
    const tileById = new Map(winnerTiles.map((t) => [t.id, t]));
    const platByVideo = new Map<string, Partial<Record<Platform, number>>>();
    for (const r of awaitingPlat) {
      if (!isPlatform(r.platform)) continue;
      platByVideo.set(r.video_id, { ...(platByVideo.get(r.video_id) ?? {}), [r.platform]: r.n });
    }

    // Approvals.
    const proposed = new Map<string, number>();
    const strOrNullText = (v: unknown): string | null => (typeof v === "string" && v.trim() ? v.trim().slice(0, 400) : null);
    const toApproval = (a: (typeof approvalRows)[number]): Approval | null => {
      const info = approvalKindInfo(a.kind);
      if (!info) return null;
      const payload = payloadOf(a.payload);
      const videoKey = payloadNum(payload, "video_id");
      const base: Approval = {
        id: a.id,
        kind: info.kind,
        departmentId: info.departmentId,
        createdAt: toIso(a.created_at),
        agentIds: [agentId(pid, info.departmentId, info.role)],
        testIds: [],
        videoCount: 0,
        hookIds: [],
        amount: 0,
        ...(a.state === "not_yet" ? { snoozed: true } : {}),
        ...(payloadOf(a.payload).simulated === true ? { isSimulated: true } : {}),
        givenInSandbox: a.given_in_sandbox,
        isDemo: a.is_demo,
      };
      if (info.kind === "post") {
        // A post batch is organic posts only. The paid test is its own `ad_test` approval.
        base.videoCount = payloadNum(payload, "variants") ?? (videoKey !== null ? (awaiting.get(String(videoKey)) ?? 0) : 0);
        if (videoKey !== null && platByVideo.has(String(videoKey))) base.platformCounts = platByVideo.get(String(videoKey));
        base.organicPosts = payloadNum(payload, "organic_posts");
      } else if (info.kind === "ad_test") {
        const terms = adTestTerms(payload);
        base.videoCount = terms.variants ?? 0;
        base.adTest = terms;
        base.amount = terms.maxTotalUsd ?? 0; // the most this approval lets the test spend, in total
        base.amountUnit = "total";
        base.summary = strOrNullText(payload.summary);
      } else if (info.kind === "budget") {
        const named = payload.winner_test_ids;
        const all = videoKey !== null ? (winnersByVideo.get(String(videoKey)) ?? []) : [];
        const tests = Array.isArray(named) ? all.filter((t) => named.map(String).includes(t.id)) : all.filter((t) => t.state === "winner");
        const terms = budgetTerms(payload);
        const extra = terms.extraPerDay ?? 0;
        const per = tests.length ? extra / (payloadNum(payload, "winners") || tests.length) : 0;
        base.testIds = tests.map((t) => t.id);
        base.amount = extra;
        base.amountUnit = "per_day"; // the engine's budget proposals are USD per day ("unit": "per_day")
        base.maxTotalUsd = terms.maxTotalUsd;
        base.unit = terms.unit;
        base.summary = strOrNullText(payload.summary);
        const det = budgetDetails(payload);
        base.pauses = det.pauses;
        base.freesPerDay = det.freesPerDay;
        if (a.state !== "approved") for (const t of tests) proposed.set(t.id, per);
      } else {
        const ids = payload.hook_ids;
        base.hookIds = Array.isArray(ids) ? ids.map(String) : [];
        base.claimLines = claimLines(payload);
        base.claimReason = strOrNullText(payload.reason);
      }
      return base;
    };
    const open = approvalRows.filter((a) => a.state !== "approved").map(toApproval).filter((a): a is Approval => a !== null);
    const approved = approvalRows
      .filter((a) => a.state === "approved")
      .sort((x, y) => +(y.decided_at ?? 0) - +(x.decided_at ?? 0))
      .slice(0, 5)
      .map(toApproval)
      .filter((a): a is Approval => a !== null);

    // Log lines and agent states.
    const matches = matchWaiting(waitingRows, approvalRows);
    const waitingAgents = new Set(
      waitingRows
        .filter((r) => {
          const m = matches.get(r.id);
          return m && m.state !== "approved";
        })
        .map((r) => r.agent),
    );
    const agents = buildRoster(pid, profile.isDemo, new Map(statusRows.map((r) => [r.agent, r.status])), waitingAgents);
    const log = logRows.map((r) => logEntry(r, pid, matches.get(r.id)));

    // Ad tests.
    const adTest = (t: TestRow): AdTest => ({
      isDemo: profile.isDemo,
      id: t.id,
      videoId: t.variant_id,
      hookId: t.hook_id ?? "",
      platform: (isPlatform(t.platform) ? t.platform : "tiktok") as Platform,
      hold3s: num(t.hold_3s),
      ctr: num(t.ctr),
      budget: num(t.budget_usd),
      state: t.state === "winner" || t.state === "paused" ? t.state : "testing",
      proposedIncrease: proposed.get(t.id) ?? 0,
      ...(t.is_simulated ? { isSimulated: true } : {}),
      ...(tileById.has(t.variant_id) ? { video: tileById.get(t.variant_id) } : {}),
    });
        const testRows = testRowsRaw.map(adTest);
    const proposalTests = open
      .filter((a) => a.kind === "budget")
      .flatMap((a) => a.testIds)
      .map((id) => winnerRows.find((w) => w.id === id))
      .filter((w): w is TestRow => Boolean(w))
      .map(adTest);
    const testSummary = summarizeTests(
      testCounts.flatMap((r) => Array.from({ length: r.n }, () => ({ state: r.state as AdTest["state"] }))),
    );

    const videoCounts = countVideos(
      postCounts.flatMap((r) => {
        const status = postStatus(r.state);
        return status && isPlatform(r.platform)
          ? Array.from({ length: r.n }, () => ({ platform: r.platform as Platform, status }))
          : [];
      }),
    );

    const postIssues: Record<string, number> = {};
    for (const r of postCounts) if (postStatus(r.state) === null && r.state !== "failed") postIssues[r.state] = (postIssues[r.state] ?? 0) + r.n;

    const budgetMoves: BudgetMove[] = moveRows.map((m) => ({
      id: m.id,
      amount: num(m.amount_usd),
      unit: m.unit,
      sandbox: m.sandbox,
      at: toIso(m.created_at),
      status: "approved",
      isDemo: m.is_demo,
    }));
    for (const a of open.filter((x) => x.kind === "budget")) {
      budgetMoves.push({ id: `bm-${a.id}`, amount: approvalAmount(proposalTests.filter((t) => a.testIds.includes(t.id))), unit: "usd per day", sandbox: sandbox, at: a.createdAt, status: "pending", isDemo: a.isDemo });
    }

    const brief = profile.brief
      ? { id: `brief-${pid}`, title: `${profile.product || profile.name}: brief`, summary: profile.brief, isDemo: profile.isDemo }
      : null;
    const hooks = batch.map((h, i) => hookItem(h, i + 1));
    const setBase = setTiles[0];
    const baseTile = setBase && setVideoId ? await baseVideoTile(sql, pid, setVideoId, setBase) : null;

    return {
      provider: "postgres",
      mode: (sandbox ? "sandbox" : "live") as RunMode,
      isDemo: profile.isDemo,
      generatedAt: new Date().toISOString(),
      profile,
      agents,
      log,
      videoCounts,
      recentVideos: recentTiles,
      variantSet: baseTile ? { base: baseTile, variants: setTiles } : null,
      window: win,
      week: weekFigures,
      allTime: allFigures,
      recentVideosAll: wallAll,
      testHours: hoursRow[0]?.hours != null && Number.isFinite(Number(hoursRow[0].hours)) ? Number(hoursRow[0].hours) : Number.isFinite(hookTest) && hookTest > 0 ? hookTest : null,
      voice: voiceRows.map((r): VoiceCast => ({
        presenterId: r.avatar_id ?? "",
        presenterName: r.avatar_name ?? "No presenter recorded",
        voiceId: r.voice_id,
        voiceGroup: r.voice_group,
        tracks: r.tracks,
        seconds: r.seconds === null ? null : num(r.seconds),
        timed: r.timed,
        isDemo: r.is_demo,
      })),
      pipeline: derivePipeline({
        jobs: jobRows,
        latestRunningLog: runningLog[0] ? { department: runningLog[0].department, at: runningLog[0].ts } : null,
        openApprovals: open.filter((a) => !a.snoozed).length,
      }),
      sandboxState,
      ...(Object.keys(postIssues).length ? { postIssues } : {}),
      trends: trendRows.map(trendItem),
      brief,
      hooks,
      presenters: avatarRows.map(presenterItem),
      testSummary,
      testRows,
      proposalTests,
      budgetMoves,
      approvals: open,
      approved,
    };
  }

  async function createProfile(input: NewProfileInput): Promise<BrandProfile> {
    needWrite();
    const clean = cleanProfileInput(input);
    const sql = db();
    const base = slugify(clean.name);
    const newId = await sql.begin(async (tx) => {
      const taken = new Set(
        (await tx<{ slug: string }[]>`select slug from profiles where slug = ${base} or slug like ${base + "-%"}`).map((r) => r.slug),
      );
      let slug = base;
      for (let n = 2; taken.has(slug); n++) slug = `${base}-${n}`;
      const [p] = await tx<{ id: string }[]>`
        insert into profiles (slug, name, allowed_claims, is_demo)
        values (${slug}, ${clean.name}, ${tx.json(clean.allowedClaims)}, false) returning id::text as id`;
      const extra = { brief: clean.brief, description: clean.brief, audience: "", category: "", price_note: "", reviews: [] };
      await tx`
        insert into brand_kits (profile_id, product_name, product_url, voice_notes, extra, is_demo)
        values (${p.id}::bigint, ${clean.product || null}, ${clean.productUrl || null}, ${clean.voiceNotes || null},
                ${tx.json(extra)}, false)`;
      await tx`
        insert into agent_log (profile_id, agent, department, message, status, is_demo)
        values (${p.id}::bigint, 'Claims checker', 'scripts',
                ${`Profile created with ${clean.allowedClaims.length} allowed ${clean.allowedClaims.length === 1 ? "claim" : "claims"}`},
                'done', false)`;
      return p.id;
    });
    const [profile] = await fetchProfiles(sql, newId);
    return profile;
  }

  async function decideApproval(profileId: string, approvalId: string, decision: Decision | "pending"): Promise<void> {
    needWrite();
    const sql = db();
    const pid = parseId(profileId, "profile");
    const aid = parseId(approvalId, "approval");
    if (!["approved", "snoozed", "pending"].includes(decision)) throw new DataError("Unknown decision.");
    await sql.begin(async (tx) => {
      const [ap] = await tx<{ id: string; kind: string; state: string; payload: unknown; is_demo: boolean; demo_profile: boolean }[]>`
        select a.id::text as id, a.kind, a.state, a.payload, a.is_demo, p.is_demo as demo_profile
        from approvals a join profiles p on p.id = a.profile_id
        where a.id = ${aid}::bigint and a.profile_id = ${pid}::bigint for update of a`;
      if (!ap) throw new DataError("Unknown approval.");
      if (demoOnly && !ap.demo_profile) throw new DataError("Unknown approval.");
      if (ap.state === "approved") throw new DataError("This approval was already approved.");
      const info = approvalKindInfo(ap.kind);
      if (!info) throw new DataError("This kind of approval is not supported yet.");
      const payload = payloadOf(ap.payload);
      const next = decision === "approved" ? "approved" : decision === "snoozed" ? "not_yet" : "pending";
      // Migration 008: a database trigger stamps `given_in_sandbox` and the decision time (from the global setting
      // `sandbox_state`) whenever an approval becomes approved. The Map never writes either column; it reads the stamp
      // back to word its messages and to mark the budget move.
      const [stamped] = await tx<{ given_in_sandbox: boolean | null }[]>`
        update approvals set state = ${next},
               decided_at = ${next === "not_yet" ? sql`now()` : null}
        where id = ${aid}::bigint
        returning given_in_sandbox`;
      const sandbox = stamped?.given_in_sandbox ?? true;
      // Claims review: the engine reads `payload.decision` as a plain word (approve / reject / not_yet).
      if (info.kind === "claims") {
        if (decision === "approved") await tx`update approvals set payload = payload || ${tx.json({ decision: "approve" })} where id = ${aid}::bigint`;
        else if (decision === "snoozed") await tx`update approvals set payload = payload || ${tx.json({ decision: "not_yet" })} where id = ${aid}::bigint`;
        else await tx`update approvals set payload = payload - 'decision' where id = ${aid}::bigint`;
      }

      let message: string | null = null;
      if (decision === "approved") {
        if (info.kind === "post") {
          const video = payloadNum(payload, "video_id");
          if (video !== null) {
            // Same job and idempotency key as the engine's approvals.decide(): queues the posting work;
            // in sandbox mode the plug-ins record it and nothing goes live.
            await tx`
              insert into jobs (type, payload, profile_id, idempotency_key, is_demo)
              values ('publishing.post_approved', ${tx.json({ approval_id: Number(aid), video_id: video })}, ${pid}::bigint,
                      ${`publishing.post_approved:approval:${aid}`}, ${ap.is_demo})
              on conflict (idempotency_key) do nothing`;
          }
          const n = payloadNum(payload, "variants");
          message = `Approved${n !== null ? ` ${n} ${n === 1 ? "video" : "videos"}` : ""} for posting (${sandbox ? "sandbox: queued, nothing is posted" : "queued"})`;
        } else if (info.kind === "ad_test") {
          // Same job and key as the engine's approvals.follow_up: the engine's guard refuses any live spend for an approval given in sandbox.
          const video = payloadNum(payload, "video_id");
          if (video !== null) {
            await tx`
              insert into jobs (type, payload, profile_id, idempotency_key, is_demo)
              values ('publishing.ad_test_approved', ${tx.json({ approval_id: Number(aid), video_id: video })}, ${pid}::bigint,
                      ${`publishing.ad_test_approved:approval:${aid}`}, ${ap.is_demo})
              on conflict (idempotency_key) do nothing`;
          }
          const max = payloadNum(payload, "max_total_usd");
          message = `Approved an ad test${max !== null ? ` of up to $${Math.round(max).toLocaleString("en-US")} in total` : ""} (${sandbox ? "sandbox: recorded, nothing is spent" : "recorded"})`;
        } else if (info.kind === "budget") {
          const amount = payloadNum(payload, "extra_usd_per_day") ?? payloadNum(payload, "extra_usd") ?? 0;
          await tx`
            insert into budget_moves (profile_id, approval_id, amount_usd, status, sandbox, is_demo)
            values (${pid}::bigint, ${aid}::bigint, ${amount}, 'approved', ${sandbox}, ${ap.is_demo})
            on conflict (approval_id) where approval_id is not null do nothing`;
          message = `Approved $${Math.round(amount).toLocaleString("en-US")} more ad spend (${sandbox ? "sandbox: recorded, nothing is spent" : "recorded"})`;
        } else {
          // Claims review: the decision word is on the approval (kind claims_review, state approved,
          // payload.decision = "approve"), where the engine's scripts.claims_review_approved reads it.
          const hookIds = Array.isArray(payload.hook_ids) ? payload.hook_ids.map(String) : [];
          message = `Recorded your approval of ${hookIds.length} flagged ${hookIds.length === 1 ? "hook" : "hooks"} for the engine to pick up${sandbox ? " (sandbox)" : ""}; nothing was rewritten here`;
        }
      } else if (decision === "snoozed") {
        message = `Not yet: you held ${info.kind === "post" ? "the post batch" : info.kind === "ad_test" ? "the ad test" : info.kind === "budget" ? "the budget move" : "the claims review"}; nothing happens until you approve`;
      }
      if (message) {
        await tx`
          insert into agent_log (profile_id, agent, department, message, status, is_demo)
          values (${pid}::bigint, ${info.role}, ${info.departmentId}, ${message}, 'done', ${ap.is_demo})`;
      }
    });
  }

  async function startMaking(profileId: string): Promise<{ jobId: string; alreadyQueued: boolean }> {
    needWrite();
    const sql = db();
    const pid = parseId(profileId, "profile");
    const [p] = await sql<{ is_demo: boolean; has_kit: boolean; brief: string | null }[]>`
      select p.is_demo, k.id is not null as has_kit, coalesce(nullif(k.extra->>'brief', ''), nullif(k.extra->>'description', '')) as brief
      from profiles p left join lateral (select * from brand_kits b where b.profile_id = p.id order by b.id desc limit 1) k on true
      where p.id = ${pid}::bigint`;
    if (!p || (demoOnly && !p.is_demo)) throw new DataError("Unknown profile.");
    if (!p.has_kit) throw new DataError("This profile has no brand kit yet.");
    if (!p.brief) throw new DataError("The brand kit has no brief yet. Add one first.");
    const day = new Date().toISOString().slice(0, 10);
    const key = `start_brief:${pid}:${day}`;
    const payload = { profile_id: Number.isSafeInteger(Number(pid)) ? Number(pid) : pid };
    const made = await sql<{ id: string }[]>`
      insert into jobs (type, payload, profile_id, idempotency_key, is_demo)
      values (${START_JOB_TYPE}, ${sql.json(payload)}, ${pid}::bigint, ${key}, ${p.is_demo})
      on conflict (idempotency_key) do nothing returning id::text as id`;
    if (made[0]) return { jobId: made[0].id, alreadyQueued: false };
    const [old] = await sql<{ id: string }[]>`select id::text as id from jobs where idempotency_key = ${key}`;
    return { jobId: old?.id ?? "", alreadyQueued: true };
  }

  async function setPresenterPicked(profileId: string, presenterId: string, picked: boolean): Promise<void> {
    needWrite();
    const sql = db();
    const pid = parseId(profileId, "profile");
    const aid = parseId(presenterId, "presenter");
    const rows = await sql`
      update avatars a set picked_by_user = ${Boolean(picked)}
      from profiles p
      where a.id = ${aid}::bigint and a.profile_id = ${pid}::bigint and p.id = a.profile_id
        ${demoOnly ? sql`and p.is_demo` : sql``}
      returning a.id`;
    if (rows.length === 0) throw new DataError("Unknown presenter.");
  }

  async function getSystemStatus(): Promise<SystemStatus> {
    const sql = db();
    const demoJoin = demoOnly ? sql`and exists (select 1 from profiles p where p.id = x.profile_id and p.is_demo)` : sql``;
    const [[spend], [queue], [beat], capRows, sandboxState] = await Promise.all([
      sql<{ n: number; total: string | null }[]>`
        select count(*)::int as n, sum(amount_usd) as total from cost_ledger x
        where ts >= date_trunc('month', now()) and slot = any(${GPU_SLOTS}::text[]) ${demoJoin}`,
      sql<{ n: number }[]>`
        select count(*)::int as n from jobs x where status in ('queued', 'running') ${demoJoin}`,
      sql<{ ts: Date; agent: string; is_demo: boolean }[]>`
        select ts, agent, is_demo from agent_log x where true ${demoJoin} order by ts desc, id desc limit 1`,
      sql<{ value: unknown; updated_at: Date }[]>`
        select value, updated_at from settings where profile_id is null and key = 'engine_weekly_capacity'`,
      readSandbox(sql),
    ]);
    const cap = Number(env.HOOKYARD_COST_CAP_USD ?? "0");
    return {
      sandbox: sandboxState.on,
      sandboxState,
      costCapUsd: Number.isFinite(cap) && cap >= 0 ? cap : 0,
      gpuSpendUsd: spend && spend.n > 0 ? num(spend.total) : null,
      queueDepth: queue?.n ?? 0,
      lastHeartbeat: beat ? { at: toIso(beat.ts), agent: beat.agent, isDemo: beat.is_demo } : null,
      weeklyCapacity: readCapacity(capRows[0]?.value, capRows[0]?.updated_at),
    };
  }

  async function listPlatformAccounts(): Promise<PlatformAccount[]> {
    const sql = db();
    try {
      const rows = await sql<AccountRow[]>`
        select id, provider, profile_id::text as profile_id, external_account_id, display_name, state, scopes,
               expires_at, has_token, is_demo
        from connect_accounts
        where ${demoOnly ? sql`is_demo` : sql`true`}
        order by provider, id`;
      return rows.map((r) => accountItem(r));
    } catch (e) {
      // Migration 007 not applied yet: no accounts to show.
      if (typeof e === "object" && e !== null && (e as { code?: string }).code === "42P01") return [];
      throw e;
    }
  }

  return {
    kind: "postgres",
    getSettings,
    listProfiles,
    getMapSnapshot,
    createProfile,
    decideApproval,
    saveSettings,
    startMaking,
    setPresenterPicked,
    getSystemStatus,
    listPlatformAccounts,
  };
}

/** settings.engine_weekly_capacity: a number of videos, or {videos, measured_at, note}. Anything else: null. */
export function readCapacity(value: unknown, updatedAt?: Date): SystemStatus["weeklyCapacity"] {
  const toNum = (v: unknown) => (typeof v === "number" && Number.isFinite(v) && v >= 0 ? v : null);
  if (toNum(value) !== null) return { videos: toNum(value)!, measuredAt: updatedAt ? toIso(updatedAt) : null, note: null };
  if (value && typeof value === "object" && !Array.isArray(value)) {
    const o = value as Record<string, unknown>;
    const videos = toNum(o.videos);
    if (videos === null) return null;
    const at = typeof o.measured_at === "string" && !Number.isNaN(Date.parse(o.measured_at)) ? new Date(o.measured_at).toISOString() : updatedAt ? toIso(updatedAt) : null;
    return { videos, measuredAt: at, note: typeof o.note === "string" ? o.note.slice(0, 200) : null };
  }
  return null;
}

const CONNECT_PROVIDERS = ["tiktok", "instagram", "youtube", "meta_ads"] as const;

export interface AccountRow {
  id: string; provider: string; profile_id: string | null; external_account_id: string; display_name: string;
  state: string; scopes: unknown; expires_at: Date | null; has_token: boolean; is_demo: boolean;
}

export function accountItem(r: AccountRow, now: number = Date.now()): PlatformAccount {
  const provider = (CONNECT_PROVIDERS as readonly string[]).includes(r.provider) ? (r.provider as PlatformAccount["provider"]) : "tiktok";
  const expired = r.expires_at !== null && r.expires_at.getTime() <= now;
  const state: PlatformAccount["state"] =
    r.state === "revoked" || r.state === "not_connected" ? "not_connected"
    : expired || r.state === "token_expired" ? "token_expired"
    : r.state === "needs_audit" ? "needs_audit"
    : "connected";
  return {
    id: r.id,
    provider,
    profileId: r.profile_id,
    externalAccountId: r.external_account_id,
    displayName: r.display_name,
    state,
    scopes: Array.isArray(r.scopes) ? r.scopes.filter((x): x is string => typeof x === "string") : [],
    expiresAt: r.expires_at ? toIso(r.expires_at) : null,
    hasToken: r.has_token,
    isDemo: r.is_demo,
  };
}

/** Variant tiles with their hook angle and first post (platform and state). `tail` adds where/order/limit. */
async function tiles(sql: Sql, pid: string, tail: postgres.PendingQuery<postgres.Row[]>): Promise<VideoTile[]> {
  const rows = await sql<TileRow[]>`
    select v.id::text as id, v.video_id::text as video_id, v.label, v.hook_id::text as hook_id,
           vd.avatar_id::text as avatar_id, h.angle, v.created_at,
           fp.platform, fp.state as post_state,
           v.storage_uri, v.meta, (v.ai_label and vd.ai_label) as ai_label, v.gates, v.gates_ok, v.is_demo,
           s.body as script
    from variants v
    join videos vd on vd.id = v.video_id
    left join scripts s on s.id = vd.script_id
    left join hooks h on h.id = v.hook_id
    left join lateral (select p.platform, p.state from posts p where p.variant_id = v.id order by p.id limit 1) fp on true
    where v.profile_id = ${pid}::bigint
    ${tail}`;
  return rows.map(toTile);
}



/** Figures for one period: `range` bounds created_at (ad tests: started_at); null means all time. */
async function periodFigures(
  sql: Sql,
  pid: string,
  testSim: postgres.PendingQuery<postgres.Row[]>,
  range: { from: string; to: string } | null,
): Promise<PeriodFigures> {
  const r = (col: string) =>
    range ? sql`and ${sql(col)} >= ${range.from}::timestamptz and ${sql(col)} < ${range.to}::timestamptz` : sql``;
  const [[base], [per], [before], [tests], [spend]] = await Promise.all([
    sql<{ bases: number; variants: number; music_on: number }[]>`
      select (select count(*) from videos v where v.profile_id = ${pid}::bigint ${r("v.created_at")})::int as bases,
             (select count(*) from variants v where v.profile_id = ${pid}::bigint ${r("v.created_at")})::int as variants,
             (select count(*) from videos v where v.profile_id = ${pid}::bigint ${r("v.created_at")}
                and v.meta->'music'->>'music' = 'on')::int as music_on`,
    sql<{ lo: number | null; hi: number | null }[]>`
      select min(n)::int as lo, max(n)::int as hi from (
        select count(x.id) as n from videos v join variants x on x.video_id = v.id
        where v.profile_id = ${pid}::bigint ${r("v.created_at")} group by v.id) q`,
    sql<{ newest: number }[]>`
      with nb as (select id from videos v where v.profile_id = ${pid}::bigint ${r("v.created_at")} order by id desc limit 1)
      select ((select count(*) from nb) + (select count(*) from variants where video_id in (select id from nb)))::int as newest`,
    sql<{ total: number; winners: number; sim: number; winners_sim: number }[]>`
      select count(*)::int as total, (count(*) filter (where t.state = 'winner'))::int as winners,
             (count(*) filter (where ${testSim}))::int as sim,
             (count(*) filter (where t.state = 'winner' and ${testSim}))::int as winners_sim
      from ad_tests t where t.profile_id = ${pid}::bigint ${r("t.started_at")}`,
    sql<{ real: string; sbx: string; other: string; n: number }[]>`
      select coalesce(sum(m.amount_usd) filter (where a.payload->>'unit' in ('per_day', 'usd per day') and not m.sandbox), 0) as real,
             coalesce(sum(m.amount_usd) filter (where a.payload->>'unit' in ('per_day', 'usd per day') and m.sandbox), 0) as sbx,
             coalesce(sum(m.amount_usd) filter (where not coalesce(a.payload->>'unit' in ('per_day', 'usd per day'), false)), 0) as other,
             count(*)::int as n
      from budget_moves m left join approvals a on a.id = m.approval_id
      where m.profile_id = ${pid}::bigint and m.status = 'approved' ${r("m.created_at")}`,
  ]);
  const f = emptyFigures();
  return {
    ...f,
    baseVideos: base.bases,
    variants: base.variants,
    finishedBefore: Math.max(0, base.bases + base.variants - (before?.newest ?? 0)),
    adTests: tests.total,
    adTestsSimulated: tests.sim,
    winners: tests.winners,
    winnersSimulated: tests.winners_sim,
    spend: { realPerDay: num(spend.real), sandboxPerDay: num(spend.sbx), unitlessUsd: num(spend.other), moves: spend.n },
    variantsPerBaseMin: per?.lo ?? null,
    variantsPerBaseMax: per?.hi ?? null,
    musicOn: base.music_on,
  };
}

/** The base video's own tile (its own file, not the first variant's). */
async function baseVideoTile(sql: Sql, pid: string, videoId: string, firstVariant: VideoTile): Promise<VideoTile> {
  const [r] = await sql<
    { id: string; storage_uri: string | null; meta: unknown; ai_label: boolean | null; gates: unknown; gates_ok: boolean | null; script: string | null; is_demo: boolean; avatar_id: string | null }[]
  >`
    select vd.id::text as id, vd.storage_uri, vd.meta, vd.ai_label, vd.gates, vd.gates_ok, vd.is_demo, vd.avatar_id::text as avatar_id, s.body as script
    from videos vd left join scripts s on s.id = vd.script_id
    where vd.id = ${videoId}::bigint and vd.profile_id = ${pid}::bigint`;
  if (!r) return { ...firstVariant, id: firstVariant.baseId, hookLetter: "base", mediaUrl: null, platform: null };
  return {
    id: r.id,
    baseId: r.id,
    hookLetter: "base",
    category: firstVariant.category,
    platform: null,
    status: "ready",
    hue: hueFor(`base-${r.id}`),
    presenterId: r.avatar_id ?? "",
    hookId: firstVariant.hookId,
    mediaUrl: firstSafeMediaUrl(metaField(r.meta, "public_url"), metaField(r.meta, "media_url"), r.storage_uri),
    aiLabel: r.ai_label !== false,
    gatesOk: r.gates_ok,
    gates: parseGates(r.gates),
    script: r.script,
    isDemo: r.is_demo,
  };
}
