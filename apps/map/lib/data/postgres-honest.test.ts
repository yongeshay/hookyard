/**
 * The acceptance-review fixes, against a local database (HOOKYARD_TEST_DATABASE_URL; skipped without it):
 * real week window, simulated and sandbox figures, inputs from sources, pipeline state, start button, approvals.
 */
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { closeAll, getSql, type Sql, DataError } from "./db";
import { createPostgresProvider } from "./postgres";
import { spendLines, weekStats } from "./derive";
import { inputStatuses } from "./derive";

const URL = process.env.HOOKYARD_TEST_DATABASE_URL;
const SCHEMA = `hk_honest_${Math.random().toString(36).slice(2, 10)}`;
const MIGRATIONS = path.resolve(__dirname, "../../../../db/migrations");

describe.skipIf(!URL)("honest figures (local database)", () => {
  let sql: Sql;
  const env = { DATABASE_URL: URL, HOOKYARD_SANDBOX: "1", HOOKYARD_TEST_HOURS: "36" };
  const owner = (e: Record<string, string | undefined> = env) => createPostgresProvider(e, { schema: SCHEMA });
  let pid = "";
  let oldVideo = "";
  let newVideo = "";
  let budgetApproval = "";
  let claimsApproval = "";
  let postApproval = "";
  let adTestApproval = "";

  beforeAll(async () => {
    await getSql(URL!).unsafe(`create schema ${SCHEMA}`);
    sql = getSql(URL!, { schema: SCHEMA });
    for (const f of readdirSync(MIGRATIONS).filter((n) => n.endsWith(".sql")).sort()) await sql.unsafe(readFileSync(path.join(MIGRATIONS, f), "utf8"));
    const [p] = await sql`insert into profiles (slug, name, is_demo) values ('honest', 'Honest Co', false) returning id::text as id`;
    pid = p.id;
    await sql`insert into brand_kits (profile_id, product_name, product_url, extra) values (${pid}::bigint, 'Flask', 'https://example.com', ${sql.json({ brief: "A brief", timezone: "Pacific/Auckland" })})`;
    const old = "now() - interval '20 days'";
    // an old base video (3 weeks ago, 2 variants, 1 simulated winner) and a new one (this week, 3 variants, music on)
    const [o] = await sql`insert into videos (profile_id, state, meta, created_at) values (${pid}::bigint, 'made', '{}', ${sql.unsafe(old)}) returning id::text as id`;
    oldVideo = o.id;
    const [n] = await sql`insert into videos (profile_id, state, storage_uri, meta) values (${pid}::bigint, 'made', 'https://acme--hookyard-files.modal.run/f/BASEFILE', ${sql.json({ music: { music: "on" } })}) returning id::text as id`;
    newVideo = n.id;
    const mk = async (video: string, label: string, ago: string | null) => {
      const [v] = await sql`insert into variants (profile_id, video_id, label, storage_uri, created_at) values (${pid}::bigint, ${video}::bigint, ${label}, 'https://cdn.example.com/' || replace(${label}, ' ', '-') || '.mp4', ${ago ? sql.unsafe(ago) : sql`now()`}) returning id::text as id`;
      return v.id;
    };
    const o1 = await mk(oldVideo, "Hook A", old);
    await mk(oldVideo, "Hook B", old);
    const n1 = await mk(newVideo, "Hook A", null);
    const n2 = await mk(newVideo, "Hook B", null);
    await mk(newVideo, "Hook C", null);
    await sql`insert into ad_tests (profile_id, variant_id, platform, state, is_simulated, sandbox, started_at) values (${pid}::bigint, ${o1}::bigint, 'reels', 'winner', true, true, ${sql.unsafe(old)})`;
    await sql`insert into ad_tests (profile_id, variant_id, platform, state, is_simulated, sandbox) values (${pid}::bigint, ${n1}::bigint, 'reels', 'winner', true, true)`;
    await sql`insert into ad_tests (profile_id, variant_id, platform, state, is_simulated, sandbox) values (${pid}::bigint, ${n2}::bigint, 'reels', 'paused', false, true)`;
    const moves = { winner_test_ids: [], unit: "per_day" };
    const [b] = await sql`insert into approvals (profile_id, kind, state, payload) values (${pid}::bigint, 'budget_move', 'pending', ${sql.json({ video_id: Number(newVideo), winners: 1, extra_usd: 10, extra_usd_per_day: 10, max_total_usd: 30, ...moves, pauses: 1, frees_usd_per_day: 5, moves: [{ test_id: 1, variant: "Hook B", kind: "pause", from_usd: 5, to_usd: 0 }] })}) returning id::text as id`;
    budgetApproval = b.id;
    const [c] = await sql`insert into approvals (profile_id, kind, payload) values (${pid}::bigint, 'claims_review', ${sql.json({ hook_ids: [1, 2], lines: ["This flask changed my life.", "Keeps drinks cold all day."], reason: "the claims reviewer gave no verdict for these lines" })}) returning id::text as id`;
    claimsApproval = c.id;
    const [po] = await sql`insert into approvals (profile_id, kind, payload) values (${pid}::bigint, 'post_batch', ${sql.json({ video_id: Number(newVideo), variants: 3, organic_posts: 3, spends_money: false })}) returning id::text as id`;
    postApproval = po.id;
    const [at] = await sql`insert into approvals (profile_id, kind, payload) values (${pid}::bigint, 'ad_test', ${sql.json({ video_id: Number(newVideo), variants: 3, daily_usd_each: 5, total_daily_usd: 15, hours: 24, max_total_usd: 30, unit: "per_day" })}) returning id::text as id`;
    adTestApproval = at.id;
  });

  afterAll(async () => {
    await getSql(URL!).unsafe(`drop schema if exists ${SCHEMA} cascade`);
    await closeAll();
  });

  it("this week counts only this week; all time counts everything; the window is in the profile's zone", async () => {
    const s = await owner().getMapSnapshot(pid);
    expect(s.window.timeZone).toBe("Pacific/Auckland");
    expect(Date.parse(s.window.end) - Date.parse(s.window.start)).toBeLessThanOrEqual(7 * 86_400_000 + 3_600_000);
    expect(Date.parse(s.window.start)).toBeLessThanOrEqual(Date.now());
    expect(Date.parse(s.window.end)).toBeGreaterThan(Date.now());
    expect(weekStats(s)).toMatchObject({ baseVideos: 1, variants: 3, videosMade: 4, hooksTested: 2, winners: 1 });
    expect(weekStats(s, "all")).toMatchObject({ baseVideos: 2, variants: 5, videosMade: 7, hooksTested: 3, winners: 2 });
    expect(s.week.finishedBefore).toBe(0);
    expect(s.recentVideos.map((v) => v.baseId)).toEqual([newVideo, newVideo, newVideo]);
    expect(s.recentVideosAll.length).toBe(5);
  });

  it("flags simulated tests and derives variants per base and music from rows", async () => {
    const s = await owner().getMapSnapshot(pid);
    expect(weekStats(s)).toMatchObject({ hooksSimulated: 1, winnersSimulated: 1 });
    expect(s.week).toMatchObject({ variantsPerBaseMin: 3, variantsPerBaseMax: 3, musicOn: 1 });
    expect(s.allTime).toMatchObject({ variantsPerBaseMin: 2, variantsPerBaseMax: 3 });
  });

  it("reads the test window from the ad_test approval, else the setting, else null", async () => {
    expect((await owner().getMapSnapshot(pid)).testHours).toBe(24); // ad_test payload.hours
    await sql`update approvals set payload = payload - 'hours' where id = ${adTestApproval}::bigint`;
    expect((await owner().getMapSnapshot(pid)).testHours).toBe(36); // HOOKYARD_TEST_HOURS
    expect((await owner({ DATABASE_URL: URL, HOOKYARD_SANDBOX: "1" }).getMapSnapshot(pid)).testHours).toBeNull();
    await sql`update approvals set payload = payload || '{"hours": 24}' where id = ${adTestApproval}::bigint`;
  });

  it("describes what each approval authorises, including the pauses, per day", async () => {
    const s = await owner().getMapSnapshot(pid);
    const b = s.approvals.find((a) => a.kind === "budget")!;
    expect(b).toMatchObject({ amount: 10, amountUnit: "per_day", unit: "per_day", maxTotalUsd: 30 });
    expect(b.pauses).toEqual([{ testId: "1", variant: "Hook B", fromUsd: 5 }]);
    expect(b.freesPerDay).toBe(5);
    const p = s.approvals.find((a) => a.kind === "post")!;
    expect(p.organicPosts).toBe(3);
    expect(p.adTest).toBeUndefined(); // a post batch is organic only
    const t = s.approvals.find((a) => a.kind === "ad_test")!;
    expect(t.adTest).toEqual({ variants: 3, dailyUsdEach: 5, totalDailyUsd: 15, hours: 24, maxTotalUsd: 30 });
    expect(t.amount).toBe(30);
    const c = s.approvals.find((a) => a.kind === "claims")!;
    expect(c.hookIds).toEqual(["1", "2"]);
    expect(c.claimLines).toEqual(["This flask changed my life.", "Keeps drinks cold all day."]);
  });

  it("a budget proposal without the new fields keeps the fallbacks", async () => {
    await sql`update approvals set payload = payload - 'max_total_usd' - 'extra_usd_per_day' - 'unit' - 'moves' where id = ${budgetApproval}::bigint`;
    const b = (await owner().getMapSnapshot(pid)).approvals.find((a) => a.kind === "budget")!;
    expect(b).toMatchObject({ amount: 10, maxTotalUsd: null, unit: null, pauses: null });
    await sql`update approvals set payload = payload || ${sql.json({ max_total_usd: 30, extra_usd_per_day: 10, unit: "per_day", moves: [{ test_id: 1, variant: "Hook B", kind: "pause", from_usd: 5, to_usd: 0 }] })} where id = ${budgetApproval}::bigint`;
  });

  it("an approval records spend per day, sandbox, and the week figure labels it", async () => {
    await owner().decideApproval(pid, budgetApproval, "approved");
    const s = await owner().getMapSnapshot(pid);
    const w = weekStats(s);
    expect(w.spend).toMatchObject({ realPerDay: 0, sandboxPerDay: 10, unitlessUsd: 0 });
    await sql`update approvals set payload = payload - 'unit' where id = ${budgetApproval}::bigint`;
    const noUnit = weekStats(await owner().getMapSnapshot(pid));
    expect(noUnit.spend).toMatchObject({ sandboxPerDay: 0, unitlessUsd: 10 });
    expect(spendLines(noUnit.spend)[0]).toMatchObject({ tag: "unit not recorded" });
    await sql`update approvals set payload = payload || '{"unit":"usd per day"}' where id = ${budgetApproval}::bigint`;
    const s2 = await owner().getMapSnapshot(pid);
    expect(weekStats(s2).spend).toMatchObject({ sandboxPerDay: 10, realPerDay: 0, unitlessUsd: 0 });
    const line = spendLines(weekStats(s2).spend)[0];
    expect(line).toMatchObject({ text: "$10 a day approved", tag: "sandbox: not spent" });
    await sql`update budget_moves set sandbox = false`;
    expect(spendLines(weekStats(await owner().getMapSnapshot(pid)).spend)[0]).toMatchObject({ text: "$10 a day approved", tag: null });
    await sql`update budget_moves set sandbox = true`;
  });

  it("never writes given_in_sandbox or the decision time: the database trigger stamps them, the Map reads them", async () => {
    // sandbox_state row (migration 008) says on
    await owner().decideApproval(pid, postApproval, "approved");
    const [row] = await sql`select given_in_sandbox, decided_at from approvals where id = ${postApproval}::bigint`;
    expect(row.given_in_sandbox).toBe(true);
    expect(row.decided_at).not.toBeNull();
    let s = await owner().getMapSnapshot(pid);
    expect(s.approved?.find((a) => a.id === postApproval)?.givenInSandbox).toBe(true);
    // the post job carries the approval id, like the engine's own follow-up
    const [job] = await sql`select payload from jobs where idempotency_key = ${`publishing.post_approved:approval:${postApproval}`}`;
    expect(job.payload).toEqual({ approval_id: Number(postApproval), video_id: Number(newVideo) });
    // turn the database switch off: the same provider (HOOKYARD_SANDBOX=1) now stamps false, because the setting wins
    const off = new Date().toISOString();
    await sql`update settings set value = ${sql.json({ on: false, off_since: off, changed_at: off, by: "test" })} where profile_id is null and key = 'sandbox_state'`;
    await owner().decideApproval(pid, adTestApproval, "approved");
    const [t] = await sql`select given_in_sandbox from approvals where id = ${adTestApproval}::bigint`;
    expect(t.given_in_sandbox).toBe(false);
    s = await owner().getMapSnapshot(pid);
    expect(s.approved?.find((a) => a.id === adTestApproval)?.givenInSandbox).toBe(false);
    expect(s.approved?.find((a) => a.id === postApproval)?.givenInSandbox).toBe(true); // cannot be rewritten
    const [j2] = await sql`select payload from jobs where idempotency_key = ${`publishing.ad_test_approved:approval:${adTestApproval}`}`;
    expect(j2.payload).toEqual({ approval_id: Number(adTestApproval), video_id: Number(newVideo) });
    await sql`update settings set value = ${sql.json({ on: true, changed_at: off, off_since: null, by: "test" })} where profile_id is null and key = 'sandbox_state'`;
  });

  it("claims approvals carry the engine's decision word: approve, not_yet; bring back clears it", async () => {
    const decision = async () => (await sql`select state, payload->>'decision' as d from approvals where id = ${claimsApproval}::bigint`)[0];
    await owner().decideApproval(pid, claimsApproval, "snoozed");
    expect(await decision()).toEqual({ state: "not_yet", d: "not_yet" });
    await owner().decideApproval(pid, claimsApproval, "pending");
    expect(await decision()).toEqual({ state: "pending", d: null });
    await owner().decideApproval(pid, claimsApproval, "approved");
    expect(await decision()).toEqual({ state: "approved", d: "approve" });
    const [c] = await sql`select given_in_sandbox, payload from approvals where id = ${claimsApproval}::bigint`;
    expect(c.given_in_sandbox).toBe(true);
    expect(c.payload.hook_ids).toEqual([1, 2]); // the engine's own fields are untouched
  });

  describe("sandbox state", () => {
    const snapOf = (e: Record<string, string | undefined>) => owner(e).getMapSnapshot(pid);
    const set = (v: object) => sql`update settings set value = ${sql.json(v)} where profile_id is null and key = 'sandbox_state'`;
    it("follows the database setting, and only falls back to the environment when the setting is absent", async () => {
      const on = await snapOf({ DATABASE_URL: URL, HOOKYARD_SANDBOX: "1" });
      expect(on.mode).toBe("sandbox");
      expect(on.sandboxState).toMatchObject({ on: true, source: "database", disagree: false });
      // database says off, environment still says on: badge follows the database, and the two disagree
      const t = new Date().toISOString();
      await set({ on: false, off_since: t, changed_at: t });
      const off = await snapOf({ DATABASE_URL: URL, HOOKYARD_SANDBOX: "1" });
      expect(off.mode).toBe("live");
      expect(off.sandboxState).toMatchObject({ on: false, dbOn: false, envOn: true, source: "database", disagree: true, offSince: t });
      expect((await owner().getSystemStatus!()).sandbox).toBe(false);
      // both off: agree
      expect((await snapOf({ DATABASE_URL: URL, HOOKYARD_SANDBOX: "0" })).sandboxState.disagree).toBe(false);
      // database on, environment off: disagree, still sandbox
      await set({ on: true, changed_at: t, off_since: null });
      const mix = await snapOf({ DATABASE_URL: URL, HOOKYARD_SANDBOX: "0" });
      expect(mix.mode).toBe("sandbox");
      expect(mix.sandboxState).toMatchObject({ on: true, envOn: false, disagree: true });
      // the engine's rule: off without a timestamp is on
      await set({ on: false });
      expect((await snapOf({ DATABASE_URL: URL, HOOKYARD_SANDBOX: "0" })).mode).toBe("sandbox");
      await set({ on: true, changed_at: t, off_since: null });
      // no row at all: the environment decides, and nothing can disagree
      await sql`delete from settings where profile_id is null and key = 'sandbox_state'`;
      const none = await snapOf({ DATABASE_URL: URL, HOOKYARD_SANDBOX: "0" });
      expect(none.mode).toBe("live");
      expect(none.sandboxState).toMatchObject({ source: "env", dbOn: null, disagree: false });
      expect((await snapOf({ DATABASE_URL: URL })).mode).toBe("sandbox");
      await sql`insert into settings(profile_id, key, value) values (null, 'sandbox_state', ${sql.json({ on: true, changed_at: t, off_since: null })})`;
    });
  });

  it("inputs come from the brand kit and real sources, not from outputs", async () => {
    let s = await owner().getMapSnapshot(pid);
    const state = (k: string) => inputStatuses(s.profile).find((i) => i.kind === k)!.state;
    expect(state("library")).toBe("missing"); // videos exist, but nobody supplied a library
    expect(state("trends")).toBe("missing");
    await sql`insert into trends (profile_id, kind, title, source, evidence) values (${pid}::bigint, 'format', 'Seed', 'seed', 'seed')`;
    s = await owner().getMapSnapshot(pid);
    expect(state("trends")).toBe("builtin");
    expect(inputStatuses(s.profile).find((i) => i.kind === "trends")!.note).toBe("built-in list, not live");
    expect(inputStatuses(s.profile).filter((i) => i.connected).map((i) => i.kind)).toEqual(["brief", "product"]);
    await sql`insert into trends (profile_id, kind, title, source, evidence_url, observed) values (${pid}::bigint, 'hook', 'Live', 'youtube', 'https://y.example/1', ${sql.json({ views: 5 })})`;
    await sql`update brand_kits set extra = extra || ${sql.json({ media: [{ uri: "x" }] })} where profile_id = ${pid}::bigint`;
    await sql`insert into ad_accounts (profile_id, provider, status) values (${pid}::bigint, 'meta', 'connected')`;
    s = await owner().getMapSnapshot(pid);
    expect(state("trends")).toBe("connected");
    expect(state("library")).toBe("connected");
    expect(state("adAccount")).toBe("connected");
  });

  it("trend evidence links are plain http(s) only; seed rows show no link", async () => {
    await sql`insert into trends (profile_id, kind, title, source, evidence, evidence_url) values (${pid}::bigint, 'ad', 'Bad link', 'meta', 'x', 'javascript:alert(1)')`;
    const s = await owner().getMapSnapshot(pid);
    const by = (t: string) => s.trends.find((x) => x.title === t)!;
    expect(by("Live").evidenceUrl).toBe("https://y.example/1");
    expect(by("Bad link").evidenceUrl).toBeNull();
    expect(by("Seed")).toMatchObject({ seed: true, evidenceUrl: null });
    expect(by("Live").evidence).not.toContain("linked evidence");
  });

  it("the Variants base tile plays the base video's own file", async () => {
    const s = await owner().getMapSnapshot(pid);
    expect(s.variantSet!.base).toMatchObject({ id: newVideo, hookLetter: "base", mediaUrl: "https://acme--hookyard-files.modal.run/f/BASEFILE" });
    expect(s.variantSet!.variants[0].mediaUrl).toBe("https://cdn.example.com/Hook-A.mp4");
  });

  it("voice view: voices cast per presenter with word-timing status", async () => {
    const [a] = await sql`insert into avatars (profile_id, external_id, name, meta) values (${pid}::bigint, 'f1', 'Face 1', '{"voice_group":"woman"}') returning id::text as id`;
    const [t1] = await sql`insert into voice_tracks (profile_id, voice_id, duration_s) values (${pid}::bigint, 'af_x', 24) returning id::text as id`;
    await sql`update videos set avatar_id = ${a.id}::bigint, voice_track_id = ${t1.id}::bigint, meta = meta || ${sql.json({ words: [{ word: "hi", start: 0, end: 0.2 }] })} where id = ${newVideo}::bigint`;
    const s = await owner().getMapSnapshot(pid);
    expect(s.voice).toEqual([expect.objectContaining({ presenterName: "Face 1", voiceId: "af_x", voiceGroup: "woman", tracks: 1, timed: 1, seconds: 24 })]);
  });

  describe("start making videos and the pipeline state", () => {
    const state = async () => (await owner().getMapSnapshot(pid)).pipeline!;
    it("starts as not started; the job row has the right type, payload and key", async () => {
      await sql`delete from jobs where profile_id = ${pid}::bigint`; // the post approval above queued the engine's own job
      expect((await state()).kind).toBe("not_started");
      const [open] = await sql`insert into approvals (profile_id, kind, payload) values (${pid}::bigint, 'budget_move', '{}') returning id::text as id`;
      expect((await state()).kind).toBe("waiting_for_approval");
      await sql`update approvals set state = 'approved' where id = ${open.id}::bigint`;
      const r = await owner().startMaking!(pid);
      expect(r.alreadyQueued).toBe(false);
      const day = new Date().toISOString().slice(0, 10);
      const [j] = await sql`select type, payload, status, idempotency_key from jobs where id = ${r.jobId}::bigint`;
      expect(j).toMatchObject({ type: "pipeline.start_brief", status: "queued", idempotency_key: `start_brief:${pid}:${day}` });
      expect(j.payload).toEqual({ profile_id: Number(pid) });
      const again = await owner().startMaking!(pid);
      expect(again).toEqual({ jobId: r.jobId, alreadyQueued: true });
      expect((await sql`select count(*)::int as n from jobs where profile_id = ${pid}::bigint`)[0].n).toBe(1);
      expect(await state()).toMatchObject({ kind: "queued", label: "Queued: waiting for the engine to pick it up" });
    });
    it("shows running with the stage, then the GPU budget wait, then failure", async () => {
      await sql`update jobs set status = 'running' where profile_id = ${pid}::bigint`;
      await sql`insert into agent_log (profile_id, agent, department, message, status) values (${pid}::bigint, 'Cutter', 'edit', 'cutting', 'running')`;
      expect(await state()).toMatchObject({ kind: "running", label: "Running: Edit", stage: "edit" });
      await sql`update jobs set status = 'queued', result = ${sql.json({ state: "waiting_for_gpu_budget" })}`;
      expect(await state()).toMatchObject({ kind: "waiting_for_gpu_budget", label: "Waiting: GPU budget used up this month" });
      // migration 008: the status itself, read first, with a running job alongside
      await sql`update jobs set status = 'waiting_for_gpu_budget', result = null`;
      expect(await state()).toMatchObject({ kind: "waiting_for_gpu_budget" });
      await sql`insert into jobs (type, payload, profile_id, status) values ('creators.film', '{}', ${pid}::bigint, 'running')`;
      expect(await state()).toMatchObject({ kind: "waiting_for_gpu_budget" });
      await sql`delete from jobs where type = 'creators.film'`;
      await sql`update jobs set status = 'dead', result = null, last_error = 'boom'`;
      expect(await state()).toMatchObject({ kind: "failed", detail: "boom" });
      await sql`update jobs set status = 'done'`;
      expect((await state()).kind).toBe("done");
    });
    it("refuses without a brief, in read-only mode and for other people's profiles", async () => {
      await expect(createPostgresProvider(env, { schema: SCHEMA, readOnly: true }).startMaking!(pid)).rejects.toBeInstanceOf(DataError);
      const [p2] = await sql`insert into profiles (slug, name) values ('nokit', 'No kit') returning id::text as id`;
      await expect(owner().startMaking!(p2.id)).rejects.toThrow(/brand kit/);
      await sql`insert into brand_kits (profile_id, extra) values (${p2.id}::bigint, '{}')`;
      await expect(owner().startMaking!(p2.id)).rejects.toThrow(/brief/);
      await expect(createPostgresProvider(env, { schema: SCHEMA, demoOnly: true }).startMaking!(pid)).rejects.toBeInstanceOf(DataError);
    });
  });
});
