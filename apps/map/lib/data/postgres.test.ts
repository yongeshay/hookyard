/**
 * Postgres provider tests. They run against a local database named by HOOKYARD_TEST_DATABASE_URL
 * (never DATABASE_URL, which may point at production) and are skipped when it is not set.
 * Each file works in its own throwaway schema.
 */
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { closeAll, getSql, type Sql } from "./db";
import { clearSimulatedCache, createPostgresProvider } from "./postgres";
import { getDataProvider, loadBootData, providerKind } from "./index";
import { platformSummaries, weekStats } from "./derive";
import { DataError } from "./db";

const URL = process.env.HOOKYARD_TEST_DATABASE_URL;
const SCHEMA = `hk_test_${Math.random().toString(36).slice(2, 10)}`;
const MIGRATIONS = path.resolve(__dirname, "../../../../db/migrations");

describe("provider selection", () => {
  it("uses postgres only when DATABASE_URL is set and the provider is not demo", () => {
    expect(providerKind({})).toBe("demo");
    expect(providerKind({ DATABASE_URL: "postgres://x/y" })).toBe("postgres");
    expect(providerKind({ DATABASE_URL: "postgres://x/y", HOOKYARD_DATA_PROVIDER: "demo" })).toBe("demo");
    expect(providerKind({ DATABASE_URL: "postgres://x/y", HOOKYARD_DATA_PROVIDER: "postgres" })).toBe("postgres");
    expect(providerKind({ HOOKYARD_DATA_PROVIDER: "postgres" })).toBe("demo");
    expect(providerKind({ DATABASE_URL: "   " })).toBe("demo");
    expect(getDataProvider({}).kind).toBe("demo");
    expect(getDataProvider({ DATABASE_URL: "postgres://x/y" }).kind).toBe("postgres");
  });
});

describe("unreachable database", () => {
  it("comes back as an error status without leaking the connection string", async () => {
    const secret = "s3cr3t-pass";
    const provider = createPostgresProvider({ DATABASE_URL: `postgres://user:${secret}@127.0.0.1:1/nope` });
    const boot = await loadBootData(provider);
    expect(boot.status).toBe("error");
    expect(boot.profiles).toEqual([]);
    expect(JSON.stringify(boot)).not.toContain(secret);
    expect(JSON.stringify(boot)).not.toContain("127.0.0.1");
    await closeAll();
  }, 20000);
});

describe.skipIf(!URL)("postgres provider (local database)", () => {
  let sql: Sql;
  const env = { DATABASE_URL: URL, HOOKYARD_SANDBOX: "1" };
  const owner = () => createPostgresProvider(env, { schema: SCHEMA });
  const viewer = () => createPostgresProvider(env, { schema: SCHEMA, demoOnly: true, readOnly: true });
  let demoId = "";
  let realId = "";
  let budgetApproval = "";
  let postApproval = "";
  let videoId = "";

  beforeAll(async () => {
    const admin = getSql(URL!);
    await admin.unsafe(`create schema ${SCHEMA}`);
    sql = getSql(URL!, { schema: SCHEMA });
    for (const f of readdirSync(MIGRATIONS).filter((n) => n.endsWith(".sql")).sort()) {
      await sql.unsafe(readFileSync(path.join(MIGRATIONS, f), "utf8"));
    }
  });

  afterAll(async () => {
    if (!URL) return;
    await getSql(URL).unsafe(`drop schema if exists ${SCHEMA} cascade`);
    await closeAll();
  });

  it("an empty database is an empty state, not an error", async () => {
    const boot = await loadBootData(owner(), { gated: true, readOnly: false, canWrite: true });
    expect(boot.status).toBe("empty");
    expect(boot.profiles).toEqual([]);
    expect(boot.settings.appName).toBe("Hookyard");
  });

  it("creates a profile with a brand kit and allowed claims", async () => {
    const p = await owner().createProfile({
      name: "  Acme Mugs  ",
      product: "Acme Mug",
      brief: "Show the mug.",
      productUrl: "https://example.com/mug",
      voiceNotes: "Dry.",
      allowedClaims: ["Dishwasher safe", " ", "Dishwasher safe", "Holds 350 ml"],
    });
    realId = p.id;
    expect(p.name).toBe("Acme Mugs");
    expect(p.isDemo).toBe(false);
    expect(p.allowedClaims).toEqual(["Dishwasher safe", "Holds 350 ml"]);
    expect([p.inputs.brief, p.inputs.product, p.inputs.voice]).toEqual(["connected", "connected", "connected"]);
    expect([p.inputs.trends, p.inputs.library, p.inputs.adAccount]).toEqual(["missing", "missing", "missing"]);
    expect(p.hasBrandKit).toBe(true);
    const [row] = await sql`select slug, allowed_claims from profiles where id = ${p.id}::bigint`;
    expect(row.slug).toBe("acme-mugs");
    expect(row.allowed_claims).toEqual(["Dishwasher safe", "Holds 350 ml"]);
    const [kit] = await sql`select product_name, extra from brand_kits where profile_id = ${p.id}::bigint`;
    expect(kit.product_name).toBe("Acme Mug");
    expect(kit.extra.brief).toBe("Show the mug.");
    const again = await owner().createProfile({ name: "Acme Mugs", product: "", brief: "", productUrl: "", voiceNotes: "", allowedClaims: [] });
    const [slug2] = await sql`select slug from profiles where id = ${again.id}::bigint`;
    expect(slug2.slug).toBe("acme-mugs-2");
  });

  it("validates input", async () => {
    const base = { name: "X", product: "", brief: "", productUrl: "", voiceNotes: "", allowedClaims: [] };
    await expect(owner().createProfile({ ...base, name: "  " })).rejects.toBeInstanceOf(DataError);
    await expect(owner().createProfile({ ...base, productUrl: "javascript:alert(1)" })).rejects.toBeInstanceOf(DataError);
  });

  it("a new profile has zeros, an idle roster and no sample numbers", async () => {
    const s = await owner().getMapSnapshot(realId);
    expect(weekStats(s)).toMatchObject({ videosMade: 0, hooksTested: 0, winners: 0, spendMoved: 0 });
    expect(s.isDemo).toBe(false);
    expect(s.mode).toBe("sandbox");
    expect(s.agents.length).toBe(23);
    expect(s.agents.every((a) => a.state === "idle" && !a.isDemo)).toBe(true);
    expect(s.brief?.summary).toBe("Show the mug.");
    expect(s.log.map((l) => l.agentName)).toEqual(["Claims checker"]);
  });

  it("saves and reads white-label settings", async () => {
    const saved = await owner().saveSettings({ appName: "Reelhouse", logoText: "Reelhouse", logoMark: "R", accent: "#AA3300", theme: "dark" });
    expect(saved.accent).toBe("#aa3300");
    expect(await owner().getSettings()).toEqual({ appName: "Reelhouse", logoText: "Reelhouse", logoMark: "R", accent: "#aa3300", theme: "dark" });
    await owner().saveSettings({ ...saved, tourOpening: "  Meet {appName}  ", tourClosing: "Try it" });
    expect(await owner().getSettings()).toMatchObject({ tourOpening: "Meet {appName}", tourClosing: "Try it" });
    await owner().saveSettings(saved);
    expect((await owner().getSettings()).tourOpening).toBeUndefined();
    await owner().saveSettings({ ...saved, appName: "Reelhouse 2" });
    expect((await owner().getSettings()).appName).toBe("Reelhouse 2");
    await expect(owner().saveSettings({ ...saved, accent: "red" })).rejects.toBeInstanceOf(DataError);
    const rows = await sql`select count(*)::int as n from settings where key = 'app_name'`;
    expect(rows[0].n).toBe(1);
  });

  describe("with a week of rows", () => {
    beforeAll(async () => {
      const [d] = await sql`insert into profiles (slug, name, allowed_claims, is_demo) values ('demo-co', 'Demo Co', '["Fits cup holders"]', true) returning id::text as id`;
      demoId = d.id;
      await sql`insert into brand_kits (profile_id, product_name, extra, is_demo) values (${demoId}::bigint, 'Demo Flask', '{"brief":"A demo brief"}', true)`;
      const [v] = await sql`insert into videos (profile_id, state, is_demo) values (${demoId}::bigint, 'made', true) returning id::text as id`;
      videoId = v.id;
      const [h1] = await sql`insert into hooks (profile_id, batch_key, text, angle, claims, status, is_demo) values (${demoId}::bigint, 'b1', 'Watch this test.', 'Proof demo', '["Fits cup holders"]', 'approved', true) returning id::text as id`;
      await sql`insert into hooks (profile_id, batch_key, text, angle, status, reject_reasons, is_demo) values (${demoId}::bigint, 'b1', 'Best flask ever.', 'Problem first', 'rejected', '["not an allowed claim"]', true)`;
      await sql`insert into scripts (profile_id, hook_id, body, is_demo) values (${demoId}::bigint, ${h1.id}::bigint, 'Hook: Watch this test.', true)`;
      const letters = ["A", "B", "C"];
      for (const l of letters) {
        // one variant per hook per video (migration 005): only Hook A carries the hook id here
        const media = l === "A" ? "https://cdn.example.com/a.mp4" : l === "B" ? "javascript:alert(1)" : "stub://videos/c.mp4";
        const [var1] = await sql`insert into variants (profile_id, video_id, hook_id, label, storage_uri, gates, gates_ok, is_demo) values (${demoId}::bigint, ${videoId}::bigint, ${l === "A" ? h1.id : null}::bigint, ${"Hook " + l}, ${media}, ${sql.json({ ok: true, failed: [], gates: { loudness: { ok: true, value: -16.2, limit: "-19..-13" } } })}, true, true) returning id::text as id`;
        for (const [i, plat] of ["tiktok", "reels", "shorts"].entries()) {
          const state = l === "C" ? "awaiting_approval" : i === 2 ? "posted" : "sandboxed";
          await sql`insert into posts (profile_id, variant_id, platform, state, is_demo) values (${demoId}::bigint, ${var1.id}::bigint, ${plat}, ${state}, true)`;
          if (l !== "C") {
            const st = l === "A" && i === 0 ? "winner" : i === 1 ? "paused" : "testing";
            await sql`insert into ad_tests (profile_id, variant_id, platform, hold_3s, ctr, budget_usd, state, is_demo) values (${demoId}::bigint, ${var1.id}::bigint, ${plat}, 0.4, 0.02, 5, ${st}, true)`;
          }
        }
      }
      const [b] = await sql`insert into approvals (profile_id, kind, payload, is_demo) values (${demoId}::bigint, 'budget_move', ${sql.json({ video_id: Number(videoId), winners: 1, extra_usd: 10 })}, true) returning id::text as id`;
      const [p] = await sql`insert into approvals (profile_id, kind, payload, is_demo) values (${demoId}::bigint, 'post_batch', ${sql.json({ video_id: Number(videoId), variants: 3, platforms: ["tiktok", "reels", "shorts"] })}, true) returning id::text as id`;
      budgetApproval = b.id;
      postApproval = p.id;
      await sql`insert into agent_log (profile_id, agent, department, message, status, is_demo) values (${demoId}::bigint, 'Budget mover', 'testing', '1 winners want $10 more ad spend', 'waiting_for_you', true)`;
      await sql`insert into agent_log (profile_id, agent, department, message, status, is_demo) values (${demoId}::bigint, 'Scheduler', 'publishing', '3 posts queued; waiting for your approval', 'waiting_for_you', true)`;
      await sql`insert into agent_log (profile_id, agent, department, message, status, is_demo) values (${demoId}::bigint, 'Cutter', 'edit', 'Cutting', 'running', true)`;
      await sql`insert into trends (profile_id, kind, title, source, evidence, observed, is_demo) values (${demoId}::bigint, 'format', 'Seed format', 'seed', 'seed', null, true)`;
      await sql`insert into trends (profile_id, kind, title, source, evidence, evidence_url, observed, is_demo) values (${demoId}::bigint, 'hook', 'Live hook', 'youtube', 'https://y/1', 'https://y/1', ${sql.json({ views: 1200 })}, true)`;
      await sql`insert into avatars (profile_id, external_id, name, picked_by_user, meta, is_demo) values (${demoId}::bigint, 'a1', 'Avatar 01', false, '{"description":"Calm"}', true)`;
    });

    it("every number is derived from the rows", async () => {
      const s = await owner().getMapSnapshot(demoId);
      expect(s.isDemo).toBe(true);
      // 1 base video and 3 variants (each posted to 3 platforms: 9 posts): 4 finished videos
      expect(weekStats(s)).toMatchObject({ videosMade: 4, baseVideos: 1, variants: 3 });
      const plats = platformSummaries(s.videoCounts);
      expect(plats.map((p) => [p.platform, p.ready, p.queued, p.posted])).toEqual([
        ["tiktok", 1, 2, 0],
        ["reels", 1, 2, 0],
        ["shorts", 1, 0, 2],
      ]);
      expect(s.testSummary).toEqual({ total: 6, winners: 1, testing: 3, paused: 2 });
      expect(weekStats(s).hooksTested).toBe(6);
      expect(weekStats(s).winners).toBe(1);
      expect(s.week.baseVideos).toBe(1);
      expect(s.variantSet?.variants.map((v) => v.hookLetter)).toEqual(["A", "B", "C"]);
      expect(s.hooks).toHaveLength(2);
      expect(s.hooks[0].script).toBe("Hook: Watch this test.");
      expect(s.hooks[1].claimsStatus).toBe("flagged");
      expect(s.hooks[1].claimsNote).toContain("not an allowed claim");
      expect(s.presenters[0].description).toBe("Calm");
      expect(s.trends.find((t) => t.title === "Seed format")).toMatchObject({ metricValue: null, change: null });
      expect(s.trends.find((t) => t.title === "Live hook")).toMatchObject({ metricValue: 1200, metricLabel: "views" });
    });

    it("video tiles carry only safe media URLs, gates and flags", async () => {
      const s = await owner().getMapSnapshot(demoId);
      const byLetter = new Map(s.variantSet!.variants.map((v) => [v.hookLetter, v]));
      expect(byLetter.get("A")!.mediaUrl).toBe("https://cdn.example.com/a.mp4");
      expect(byLetter.get("B")!.mediaUrl).toBeNull();
      expect(byLetter.get("C")!.mediaUrl).toBeNull();
      expect(byLetter.get("A")!.gates).toEqual([{ name: "loudness", ok: true, value: -16.2, limit: "-19..-13" }]);
      expect(byLetter.get("A")).toMatchObject({ gatesOk: true, aiLabel: true, isDemo: true });
      expect(s.week.finishedBefore).toBe(0);
    });

    it("post batches count videos per platform; simulated stats are flagged when the column exists", async () => {
      let s = await owner().getMapSnapshot(demoId);
      const post = s.approvals.find((a) => a.kind === "post")!;
      expect(post.platformCounts).toEqual({ tiktok: 1, reels: 1, shorts: 1 });
      expect(s.testRows.every((t) => !t.isSimulated)).toBe(true);
      expect(s.proposalTests[0].video?.hookLetter).toBe("A");
      await sql`alter table ad_tests add column if not exists is_simulated boolean not null default false`;
      await sql`update ad_tests set is_simulated = true where profile_id = ${demoId}::bigint and state = 'paused'`;
      clearSimulatedCache(); // the column list is cached for a minute
      s = await owner().getMapSnapshot(demoId);
      const paused = s.testRows.filter((t) => t.state === "paused");
      expect(paused.length).toBeGreaterThan(0);
      expect(paused.every((t) => t.isSimulated)).toBe(true);
      expect(s.testRows.filter((t) => t.state !== "paused").every((t) => !t.isSimulated)).toBe(true);
      await sql`update ad_tests set is_simulated = false`;
    });

    it("system status reads the queue, the ledger and the log, and says null when unmeasured", async () => {
      let st = await owner().getSystemStatus!();
      expect(st.sandbox).toBe(true);
      expect(st.gpuSpendUsd).toBeNull();
      expect(st.weeklyCapacity).toBeNull();
      expect(st.lastHeartbeat?.agent).toBeTruthy();
      const q0 = st.queueDepth!;
      await sql`insert into jobs (type, profile_id, is_demo) values ('noop', null, false)`;
      await sql`insert into cost_ledger (profile_id, slot, plugin, amount_usd, is_demo) values (${demoId}::bigint, 'avatar', 'modal', 0, true)`;
      await sql`insert into cost_ledger (profile_id, slot, plugin, amount_usd, is_demo) values (${demoId}::bigint, 'brain', 'gemini', 5, true)`;
      await sql`insert into settings (profile_id, key, value) values (null, 'engine_weekly_capacity', ${sql.json({ videos: 420, measured_at: "2026-12-09T00:00:00Z", note: "M3 bake-off" })})`;
      st = await owner().getSystemStatus!();
      expect(st.queueDepth).toBe(q0 + 1);
      expect(st.gpuSpendUsd).toBe(0); // a GPU row exists: measured, $0; the brain row is not GPU
      expect(st.weeklyCapacity).toEqual({ videos: 420, measuredAt: "2026-12-09T00:00:00.000Z", note: "M3 bake-off" });
    });

    it("lists platform accounts (006 tables through the 007 view) without tokens", async () => {
      expect(await owner().listPlatformAccounts!()).toEqual([]);
      const [tt] = await sql`insert into platform_accounts (profile_id, platform, handle, status, audited, is_demo)
                             values (${demoId}::bigint, 'tiktok', 'demo_tt', 'connected', true, true) returning id::text as id`;
      await sql`insert into platform_accounts (profile_id, platform, handle, display_name, status, audited, is_demo)
                values (${demoId}::bigint, 'shorts', 'demo_yt', 'Demo channel', 'connected', false, true)`;
      await sql`insert into platform_accounts (profile_id, platform, handle, status, is_demo)
                values (${realId}::bigint, 'reels', 'real_ig', 'not_connected', false)`;
      await sql`insert into ad_accounts (profile_id, provider, external_ref, status, is_demo)
                values (${demoId}::bigint, 'meta', 'act_1', 'connected', true)`;
      await sql`insert into platform_credentials (profile_id, provider, account_ref, access_token_enc, key_id, key_version, expires_at)
                values (${demoId}::bigint, 'tiktok', ${tt.id}, convert_to('v1.secret-ciphertext', 'UTF8'), 'HOOKYARD_TOKEN_KEY', 1, now() - interval '1 day')`;
      const accts = await owner().listPlatformAccounts!();
      const by = (p: string) => accts.filter((a) => a.provider === p).map((a) => [a.displayName, a.state, a.hasToken]);
      expect(by("tiktok")).toEqual([["demo_tt", "token_expired", true]]);
      expect(by("youtube")).toEqual([["Demo channel", "needs_audit", false]]);
      expect(by("instagram")).toEqual([["real_ig", "not_connected", false]]);
      expect(by("meta_ads")).toEqual([["act_1", "connected", false]]);
      expect(JSON.stringify(accts)).not.toContain("secret-ciphertext");
      // read-only viewers see demo rows only
      expect((await viewer().listPlatformAccounts!()).map((a) => a.provider).sort()).toEqual(["meta_ads", "tiktok", "youtube"]);
      // a sealed token needs its key version
      await expect(sql`insert into platform_credentials (profile_id, provider, account_ref, access_token_enc)
                       values (${demoId}::bigint, 'meta_ads', '999', convert_to('x', 'UTF8'))`).rejects.toThrow();
    });

    it("post states of migration 006: publishing and rate limited count as queued, held ones are reported", async () => {
      const made: string[] = [];
      for (const [i, st] of ["publishing", "rate_limited", "needs_audit", "auth_expired"].entries()) {
        const [v] = await sql`insert into variants (profile_id, video_id, label, is_demo) values (${demoId}::bigint, ${videoId}::bigint, ${"Hook " + "PQRS"[i]}, true) returning id::text as id`;
        made.push(v.id);
        await sql`insert into posts (profile_id, variant_id, platform, state, is_demo) values (${demoId}::bigint, ${v.id}::bigint, 'tiktok', ${st}, true)`;
      }
      const before = platformSummaries((await owner().getMapSnapshot(demoId)).videoCounts);
      const s = await owner().getMapSnapshot(demoId);
      expect(s.postIssues).toEqual({ needs_audit: 1, auth_expired: 1 });
      expect(before.find((p) => p.platform === "tiktok")!.queued).toBe(2 + 2); // 2 sandboxed before, plus publishing and rate_limited
      await sql`delete from variants where id = any(${made}::bigint[])`;
    });

    it("approvals, waiting log lines and agent states line up", async () => {
      const s = await owner().getMapSnapshot(demoId);
      const budget = s.approvals.find((a) => a.kind === "budget")!;
      expect(budget.amount).toBe(10);
      expect(budget.testIds).toHaveLength(1);
      expect(s.proposalTests[0].proposedIncrease).toBe(10);
      const post = s.approvals.find((a) => a.kind === "post")!;
      expect(post.videoCount).toBe(3);
      expect(s.log.filter((l) => l.status === "waiting").map((l) => l.approvalId).sort()).toEqual([budget.id, post.id].sort());
      const state = (role: string) => s.agents.find((a) => a.role === role)!.state;
      expect(state("Budget mover")).toBe("waiting");
      expect(state("Scheduler")).toBe("waiting");
      expect(state("Cutter")).toBe("working");
      expect(state("Hook writer")).toBe("idle");
    });

    it("read-only viewers see demo profiles only and cannot write", async () => {
      expect((await viewer().listProfiles()).map((p) => p.id)).toEqual([demoId]);
      await expect(viewer().getMapSnapshot(realId)).rejects.toBeInstanceOf(DataError);
      await expect(viewer().decideApproval(demoId, postApproval, "approved")).rejects.toBeInstanceOf(DataError);
      await expect(viewer().createProfile({ name: "N", product: "", brief: "", productUrl: "", voiceNotes: "", allowedClaims: [] })).rejects.toBeInstanceOf(DataError);
      await expect(viewer().saveSettings({ appName: "A", logoText: "A", logoMark: "A", accent: "#000000", theme: "light" })).rejects.toBeInstanceOf(DataError);
      const all = (await owner().listProfiles()).map((p) => p.isDemo);
      expect(all).toEqual([false, false, true]); // real profiles first
    });

    it("Not yet keeps the approval open and logs it; bring back reopens", async () => {
      await owner().decideApproval(demoId, postApproval, "snoozed");
      let s = await owner().getMapSnapshot(demoId);
      expect(s.approvals.find((a) => a.id === postApproval)?.snoozed).toBe(true);
      const [{ state }] = await sql`select state from approvals where id = ${postApproval}::bigint`;
      expect(state).toBe("not_yet");
      expect(s.log[0].message).toMatch(/^Not yet/);
      expect(s.log[0].agentName).toBe("Scheduler");
      await owner().decideApproval(demoId, postApproval, "pending");
      s = await owner().getMapSnapshot(demoId);
      expect(s.approvals.find((a) => a.id === postApproval)?.snoozed).toBeUndefined();
    });

    it("Approve (post) queues the engine's job once, posts nothing, and logs", async () => {
      await owner().decideApproval(demoId, postApproval, "approved");
      const jobs = await sql`select type, payload, idempotency_key, status from jobs where profile_id = ${demoId}::bigint`;
      expect(jobs).toHaveLength(1);
      expect(jobs[0]).toMatchObject({ type: "publishing.post_approved", status: "queued", idempotency_key: `publishing.post_approved:approval:${postApproval}` });
      expect(jobs[0].payload).toEqual({ approval_id: Number(postApproval), video_id: Number(videoId) }); // same payload as the engine's own follow-up
      const [{ n }] = await sql`select count(*)::int as n from posts where profile_id = ${demoId}::bigint and state = 'posted'`;
      expect(n).toBe(2); // unchanged: the map posts nothing itself
      const s = await owner().getMapSnapshot(demoId);
      expect(s.approvals.some((a) => a.id === postApproval)).toBe(false);
      expect(s.approved?.map((a) => a.id)).toContain(postApproval);
      expect(s.log[0].message).toContain("sandbox: queued, nothing is posted");
      await expect(owner().decideApproval(demoId, postApproval, "approved")).rejects.toBeInstanceOf(DataError);
      const [{ n: jobsAfter }] = await sql`select count(*)::int as n from jobs where profile_id = ${demoId}::bigint`;
      expect(jobsAfter).toBe(1);
      expect(s.agents.find((a) => a.role === "Scheduler")!.state).toBe("idle");
    });

    it("Approve (budget) records a move that spend-moved counts", async () => {
      const before = weekStats(await owner().getMapSnapshot(demoId)).spendMoved;
      await owner().decideApproval(demoId, budgetApproval, "approved");
      const s = await owner().getMapSnapshot(demoId);
      expect(weekStats(s).spendMoved).toBe(before + 10);
      const [m] = await sql`select amount_usd, sandbox from budget_moves where approval_id = ${budgetApproval}::bigint`;
      expect(Number(m.amount_usd)).toBe(10);
      expect(m.sandbox).toBe(true);
      expect(s.proposalTests).toHaveLength(0);
      expect(s.agents.find((a) => a.role === "Budget mover")!.state).toBe("idle");
    });

    it("rejects approvals of another profile and bad ids", async () => {
      await expect(owner().decideApproval(realId, budgetApproval, "snoozed")).rejects.toBeInstanceOf(DataError);
      await expect(owner().decideApproval(demoId, "1; drop table profiles", "approved")).rejects.toBeInstanceOf(DataError);
    });

    it("saves picked presenters", async () => {
      const s = await owner().getMapSnapshot(demoId);
      const id = s.presenters[0].id;
      await owner().setPresenterPicked!(demoId, id, true);
      expect((await owner().getMapSnapshot(demoId)).presenters[0].picked).toBe(true);
      await expect(viewer().setPresenterPicked!(demoId, id, false)).rejects.toBeInstanceOf(DataError);
    });
  });
});
