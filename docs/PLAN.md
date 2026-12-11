# Hookyard: technical build plan

**Status:** Draft 13 (Modal, Vercel Postgres and CI-status decisions applied 2026-12-10); draft 12 (first draft, 10 refinement passes, then your choices of 10 Dec locked in). The build starts once Window 1 is done.
**Reference:** Instagram reel `DgAfEqqj-zk` by @skilltreeos, 46.4 s, posted 21 Nov 2026.
**Scope:** a new, standalone project. It shares no code, repo or data with any other project.

---

## 0. How I read the request

| You asked for | What the plan does |
|---|---|
| Watch the video | Done: 24 full frames (every 2 s) plus 12 zoomed crops. I could not hear the audio; the on-screen captions carry the narration. |
| A rebuild with 100% functionality | The reel is an animated explainer, not a recording of running software, and it labels its own stats "illustrative numbers". So the plan builds the real system the reel describes: a live control map plus a working engine behind every box on it. |
| Looks the same | Same information, same panels, same interactions and the same guided walkthrough. The visual design is original to this project (own name, logo, colours, type); I don't copy SkillTree's branding or artwork. |
| Only two manual windows | Window 1 before the build, Window 2 after it. Section 8. |
| Fable 5.2 leads, Opus and cheaper agents do tasks | Section 9. |
| Check against the video 10 times at the end | Section 10. |
| Where to run | Here, in this cloud workspace. Section 9.1. |

---

## 1. What the reel shows (scene log)

| Time | On-screen caption | What appears |
|---|---|---|
| 0–3 s | "These AI agents make 1,000+ UGC videos a week" | Full map: inputs row, 8 department cards around a central hub ("112 AI agents"), stats strip, agent log, wall of video clips |
| 3–5 s | "Here is the whole map" | Same, counters ticking |
| 5–11 s | "Fourteen AI agents / watch TikTok and Reels / the formats and hooks" | Trend Research opens: "40 rising formats pulled today" with 5 example cards (format, hook, sound, each with views or usage) |
| 11–17 s | "Scripts and hooks / and fifty hook scripts / a different angle" | Scripts opens: fan of nodes numbered 1–50, "1 brief, 50 hooks", 5 sample hook cards |
| 17–22 s | "Every script gets / and you pick the faces" | AI Creators opens: "48 AI avatars, 20 shown", grid of faces, some ticked, "Avatar 09, picked by you" |
| 22–27 s | "The brand uses / voiceover, cuts, captions and music" | Counter pill "1,190 → 1,233 videos this week" over two scrolling rows of finished clips, each tagged `ugc-NN` and a category |
| 27–33 s | "Variants / each with a different first three seconds" | One video on the left, grid of 20 versions labelled Hook A–T, "1 video, 20 hooks" |
| 33–36 s | "Live on TikTok," | Publishing opens: TikTok 412 posted, Reels 388 posted, Shorts 440 posted (sums to 1,240) |
| 36–40 s | "The numbers / get the budget" | Testing table "live ads, 48 hours", columns 3 s hold, CTR, budget; rows marked Winner, Testing, Paused |
| 40–44 s | "Nothing goes live / one tap" | Phone card: "Waits for you. 3 winners want $1,800 more ad spend", Approve / Not yet, "212 videos ready to post, Review" |
| 44–46 s | "Comment UGC" | Full map again |

**Fixed panels on screen throughout**

- **01 What it starts from:** Brand brief, Product page, Past ads, TikTok trends, Reviews, Brand voice, Reels library, Ad account.
- **Departments and named agents** (agent counts as shown): Trend Research 14 (Trend scanner, Hook miner, Format spotter, Ad library reader) · Scripts and Hooks 22 (Hook writer, Script writer) · AI Creators 18 (Avatar caster, Set dresser, Lip sync check) · Voice 9 (Voice caster, Read director, Pacing check) · Edit 16 (Cutter, Caption burner, B-roll picker, Music matcher) · Variants 12 (Hook swapper) · Publishing 10 (Scheduler, Ad uploader) · Testing 11 (Hook tester, Winner picker, Budget mover). Total 112.
- **02 This week:** Videos made, Hooks tested, Winners, Spend moved.
- **03 Made this week:** 20 clips, 3 rows, looping.
- **04 Agent log:** timestamped lines with status "done" or "waiting for you".

**The arithmetic hidden in the reel:** 1,240 videos = 62 base videos × 20 hooks. 3,720 hooks tested = 1,240 × 3 platforms. This matters: the engine only has to film about 62 full videos a week and swap the first three seconds.

---

## 2. What gets built

1. **The Map (web dashboard).** Every panel in section 1, live. Click a department and it opens the same detail view the reel zooms into.
2. **The Engine.** Eight departments of real workers that turn one brand's inputs into finished vertical videos.
3. **The Approve screen.** A phone-sized page with Approve / Not yet / Review. Posting and ad-budget moves wait there.
4. **Tour mode.** One button replays the reel's 46-second walkthrough, beat for beat, on your own live data.
5. **Brand profiles (white-label).** "New profile" takes a brand kit and gives that brand its own trends, scripts, presenters, videos, numbers and approvals. A switcher on the Map moves between profiles. The app's own name, logo and colours are settings, so it can be re-skinned without code.

**Three rules the build follows**

- **Real numbers only.** Every figure on the Map comes from a database row. Agent counts show the workers that actually exist. Before real data exists, a clearly labelled Demo switch fills the Map with sample data.
- **Original look.** Own name, logo, palette and type.
- **Honest content.** Section 7.

---

## 3. Department specs

| Dept | Workers (from the reel) | Input → output | Runs on |
|---|---|---|---|
| Trend Research | Trend scanner, Hook miner, Format spotter, Ad library reader | Public trend feeds and ad libraries → ranked list of formats, hooks, sounds with evidence links | LLM + fetchers, scheduled daily |
| Scripts and Hooks | Hook writer, Script writer, **Claims checker (added)** | 1 brief → 50 hooks + scripts, each tagged with angle and checked against the brand's allowed claims | LLM |
| AI Creators | Avatar caster, Set dresser, Lip sync check | Script → talking-avatar footage; you pick faces from a gallery | GPU plug-in |
| Voice | Voice caster, Read director, Pacing check | Script → voice track with timing | TTS plug-in |
| Edit | Cutter, Caption burner, B-roll picker, Music matcher | Footage + voice → finished 9:16 video with captions, product shots, music | FFmpeg, whisper.cpp, HyperFrames |
| Variants | Hook swapper | 1 finished video → 20 versions, new first 3 s each | FFmpeg |
| Publishing | Scheduler, Ad uploader | Approved videos → queued posts per platform, within each platform's limits | Platform adapters |
| Testing | Hook tester, Winner picker, Budget mover | Live stats → Winner / Testing / Paused; budget proposals sent to Approve | Ads adapter + rules |

---

## 4. Architecture

```
repo/
  apps/map/          Next.js dashboard + Approve screen + Tour mode   (Vercel)
  engine/            department workers, job queue, plug-in loader
  plugins/           brain/ voice/ avatar/ render/ publish/ ads/ trends/
  render/            HyperFrames templates (captions, overlays), FFmpeg recipes
  gpu/               Modal apps for avatar + lip-sync jobs
  docs/PLAN.md       this file: the source of truth during the build
  docs/PROGRESS.md   milestone log, parking lot, cost ledger
  tests/             unit, pipeline, visual, acceptance checklist
```

- **Database:** Postgres from a Vercel database add-on (connection string arrives as `DATABASE_URL`). Jobs, videos, stats, approvals, cost ledger.
- **File storage:** an object-storage plug-in slot, provider chosen later. M0 defines the interface and a local-folder stub only.
- **Job queue:** a table in Postgres. Jobs are idempotent and resumable.
- **CPU work** (cut, caption, variants): GitHub Actions runners.
- **GPU work** (avatars, lip-sync, voice): Modal (free monthly credit, check the current amount), or a paid API. All Modal and LLM calls run inside GitHub Actions, because the keys exist only as GitHub Actions secrets (`GEMINI_API_KEY`, `MODAL_TOKEN_ID`, `MODAL_TOKEN_SECRET`).
- **Every model is a plug-in** with one interface per slot, so any of them can be swapped without touching the rest.

| Slot | Free default | Paid upgrade |
|---|---|---|
| Brain (LLM) | Any free-tier LLM key | Claude API |
| Voice | Open-source TTS (candidates: Kokoro, Piper) | ElevenLabs or similar |
| Avatar + lip-sync | Open-source models on Modal GPU (candidates: MuseTalk, LatentSync, EchoMimic; picked by bake-off in M3) | HeyGen API or similar |
| Captions timing | whisper.cpp (installed) | not needed |
| Render | HyperFrames + FFmpeg (installed) | not needed |
| Publish | Each platform's official API | A posting service whose app is already approved by the platforms |
| Ads | Official ads APIs | same |

Free-stack avatars will look less lifelike than the clips in the reel. The paid slot closes that gap.

---

## 5. Volume and cost

Assumption (mine): a 25-second video with a 3-second hook.

- Base footage: 62 × 25 s = 26 min/week
- Hook footage: 1,240 × 3 s = 62 min/week
- **Total avatar footage: about 88 min/week** (versus 517 min if every video were filmed whole)

| Route | Weekly cost at reel volume | Note |
|---|---|---|
| Paid avatar API | about $53 to $630 | HeyGen lists $0.60 to $7.20 per minute depending on engine |
| Modal free credit | $0 | Capacity is whatever the free Modal credit renders. M3 measures it; the Map then shows your true weekly ceiling. |

Your choice: free route, $0 cap. I can't promise 1,000+ a week on it until M3 measures the ceiling. Switching a slot to paid is a setting plus a key, no rebuild.

---

## 6. Platform rules the build is designed around

| Platform | Rule | How the build handles it |
|---|---|---|
| TikTok | Posts from an unaudited app are private-only; public posting needs TikTok's audit | Adapter built and tested in private mode; audit submitted in Window 2. Shortcut: a posting service with an audited app. |
| Instagram | 50 API posts per account per 24 h (some Meta pages say 100); Business or Creator account required | Rate limiter per account; queue spreads posts |
| YouTube | Uploads from an unaudited API project are locked private; default 100 uploads a day | Same pattern: private test, audit in Window 2 |
| All three | AI-generated realistic content must be labelled | Label set automatically on every post |
| All three | Many near-identical posts on one account reads as spam | The 20 variants go to ad tests; organic posting is capped per account |

Consequence: the engine can be finished and proven end to end in private mode, but public posting on TikTok and YouTube starts when their audits clear (days to weeks, their timing).

---

## 7. Content rules (not negotiable)

- **No invented customer testimonials.** The reel's sample hooks are first-person customer claims spoken by avatars who don't exist. I won't build that. Scripts are written in a presenter voice, or quote real reviews you supply, attributed as reviews.
- The US FTC rule in force since Oct 2024 bans testimonials from people who don't exist, AI-generated ones included, with penalties up to $51,744 per violation.
- Product claims are limited to a list you approve in Window 1; the Claims checker blocks anything else.
- Avatars are synthetic faces, never a real person's likeness.
- Music only from royalty-free or platform-licensed sources.
- Trend research reads public trend pages and ad libraries; it copies ideas and formats, never other people's footage.

---

## 8. The two manual windows

### Window 1: before the build (about an hour)

1. Done: name is Hookyard; free plug-ins with a paid switch; $0 cap; white-label with brand profiles.
2. No brand kit needed. The build tests on a fictional demo brand that I create and label as a demo. You add real brands in Window 2 with "New profile".
3. Create an empty GitHub repo and give me push access.
4. Create the hosting, database (Vercel Postgres add-on) and Modal accounts on the list I'll send (exact sign-up links), and paste each key into the repo's GitHub Actions secrets yourself. I never see or type keys.
5. Allow the build's hosts in Settings > Capabilities (I'll give the exact list).
6. Say yes to installing the extra repos in section 11.

### Window 2: after the build (about an hour, plus waiting on platforms)

1. Walk through the Map and the first batch of real videos.
2. Sign in to TikTok, Instagram, YouTube and the ad account on the Connect page (your logins, typed by you).
3. Submit the TikTok and YouTube audit forms I'll have pre-filled.
4. Create your first real brand with "New profile" and pick its faces.
5. Tap Approve on the first batch.

**Between the windows I don't ask you for anything.** If something unexpectedly needs you, it goes into the parking lot in `PROGRESS.md`, that one piece waits for Window 2, and everything else keeps building.

During the build the engine runs in **sandbox mode**: it makes real videos, posts nothing and spends nothing beyond your cap.

---

## 9. The autonomous build

### 9.1 Where it runs

Here, in this cloud workspace: it can dispatch agents on different models, push to GitHub, and keep working unattended. Long GPU and render jobs run on Modal and GitHub Actions, not in the workspace. I schedule my own check-ins so the build resumes by itself between sessions.

### 9.2 Crew

| Role | Model | Does |
|---|---|---|
| Lead | Fable 5.2 | Owns the plan, cuts work into packages, integrates, decides, runs every plan check |
| Senior builders | Opus 5.5 agents | Engine core and queue, avatar/lip-sync integration, Map animation and Tour mode |
| Builders | Sonnet 5.5 agents | Plug-in adapters, database, dashboard panels, Approve screen |
| Runners | Haiku 5.5 agents | Boilerplate, test data, copy, checklist sweeps |
| Independent reviewer | Opus 5.5 agent that has not seen the build | Final acceptance passes |

### 9.3 Milestones

Each ends with a **plan check**: re-read this file, compare, log the result in `PROGRESS.md`, fix drift before moving on.

| # | Milestone | Done when |
|---|---|---|
| M0 | Skeleton | Repo, Vercel Postgres database, queue, plug-in loader, sandbox mode, CI that reports to `ci-status` |
| M1 | The Map, static + profiles | All panels render from the database for the demo profile; profile switcher and white-label settings work |
| M2 | Scripts + Trends | 1 brief → 50 checked hooks; daily trend list with evidence |
| M3 | Voice + Creators | Bake-off picks the models; one talking-avatar clip passes lip-sync check; weekly capacity measured |
| M4 | Edit | One finished 9:16 video with captions, product shots, music |
| M5 | Variants | 1 video → 20 versions, automatically |
| M6 | Publishing + Testing | Adapters pass in private/sandbox mode; winner rules run on recorded stats |
| M7 | Approve + Tour | Phone screen works; Tour replays the reel's beats on live data |
| M8 | Full week rehearsal | The engine runs a whole simulated week unattended; Map shows true totals; a second profile created from scratch runs clean |

Estimate: M0–M2 are quick; M3 is the slow one because it waits on GPU jobs. I'll give a real schedule after M3's benchmark.

### 9.4 When something fails

Plug-in fails → next candidate in that slot. Modal credit runs out → queue pauses and says so on the Map. A video fails quality checks (lip-sync mismatch, cut-off captions, wrong length) → rejected and remade. Cost cap reached → paid calls stop.

---

## 10. Final check: 10 passes against the reel

I re-open the reel for each pass and compare it with the build.

1. Scene by scene: all 11 scenes in section 1 exist in Tour mode, in order
2. Panel inventory: every panel, label and counter
3. Every named agent is a real worker that ran
4. Numbers trace to database rows (no decorative figures)
5. Each department's detail view matches its reel zoom, element by element
6. Timing and motion of Tour mode against the reel's 46 s
7. Approve flow: nothing posts or spends without a tap
8. One brief → finished videos, untouched by hand
9. Content rules: sample of scripts and videos audited
10. Independent reviewer repeats 1–9 cold and tries to break it

Any miss goes back to the builders and the pass is rerun. I'll report anything that still differs, plainly.

---

## 11. GitHub repos

**Installed:** FFmpeg, whisper.cpp (with base model), yt-dlp, HyperFrames, Remotion.
Remotion stays as a spare; HyperFrames + FFmpeg cover rendering.

**To install in Window 1, with your yes** (I verify each before installing): the Modal client (runs in GitHub Actions); one open-source TTS; the lip-sync candidates for the bake-off. Only on the free route.

---

## 12. What I can't promise

- 1,000+ videos a week on free GPU, until M3 measures it.
- Public posting dates on TikTok and YouTube: their audits decide.
- Reel-level avatar realism on the free stack.
- That ads win. The Testing department measures; it doesn't guarantee.

---

## 13. Refinement log (10 passes)

| Pass | Lens | Change made |
|---|---|---|
| 1 | Reel coverage | Added agent log, per-platform counters, 48-hour test table, Tour mode |
| 2 | Truth of numbers | Reel labels stats illustrative → real-numbers rule and labelled Demo switch |
| 3 | Budget | Rebuilt the stack as swappable plug-ins with a free default in every slot |
| 4 | Volume maths | Found 62 × 20; engine films bases once and swaps hooks (about 6× less footage) |
| 5 | Platform rules | Added rate limiters, private-mode testing, audits moved to Window 2, posting-service shortcut |
| 6 | Honesty and law | Added Claims checker, presenter-voice scripts, AI labels, music and likeness rules |
| 7 | Autonomy | Two windows, sandbox mode, spending cap, parking lot, keys handled only by you |
| 8 | Build crew | Model per role, plan check at every milestone, independent reviewer |
| 9 | Failure modes | Fallback plug-ins, quality gates, resumable queue, cost ledger |
| 10 | Simplify | One renderer; comment replies left for later |
| 11 | Your choices | Name set; free route with paid switch; $0 cap; brand profiles and white-label settings added; demo brand replaces the Window 1 brand kit |

---

## 14. Sources

- TikTok content sharing guidelines: https://developers.tiktok.com/docs/en/content-sharing-guidelines
- Instagram content publishing: https://developers.facebook.com/docs/instagram-platform/content-publishing/
- YouTube videos.insert: https://developers.google.com/youtube/v3/docs/videos/insert
- YouTube quota and audits: https://developers.google.com/youtube/v3/guides/quota_and_compliance_audits
- FTC rule on fake reviews and testimonials: https://www.ftc.gov/news-events/news/press-releases/2024/08/federal-trade-commission-announces-final-rule-banning-fake-reviews-testimonials
- HeyGen API pricing: https://help.heygen.com/en/articles/10060327-heygen-api-pricing-credits-explained

---

## 15. Decisions log

**2026-12-10**

- GPU work runs on **Modal**, never Kaggle.
- Modal and LLM calls happen only inside **GitHub Actions**. The only copies of the keys (`GEMINI_API_KEY`, `MODAL_TOKEN_ID`, `MODAL_TOKEN_SECRET`) are GitHub Actions secrets; no secret exists in the build workspace and none is ever printed, logged or committed.
- Database is **Postgres from a Vercel database add-on** (`DATABASE_URL` arrives later). File storage is an object-storage plug-in slot, provider chosen later; M0 defines the interface only.
- Budget is **$0**. Free options are the default everywhere; paid options are plug-ins switched on by config. `HOOKYARD_COST_CAP_USD` defaults to 0 and paid plug-ins refuse while it is 0.
- Sandbox mode (`HOOKYARD_SANDBOX`) is **on by default**: publish and ads plug-ins refuse live calls and record what they would have done.
- The workspace cannot read GitHub Actions results through the API, so every workflow writes a small JSON result (booleans, counts, error class names only) to an orphan branch named `ci-status`.
- The Gemini free-tier brain plug-in is configurable by `HOOKYARD_GEMINI_MODEL`.

**2026-12-10 (acceptance fixes)**

- An approval authorises a live action only if it was given with the database sandbox switch off and after it was turned off (`approvals.given_in_sandbox`, set by a trigger). Live needs both switches off: `HOOKYARD_SANDBOX=0` on the runner and `sandbox_state` in the database.
- The paid hook test is its own approval (`ad_test`) that states its maximum spend per day and in total; a post batch approval covers organic posts only. Budget moves state per-day and total amounts and the pauses.
- `HOOKYARD_COST_CAP_USD` is a monthly cash cap that counts the maximum possible spend of every live ad action before it runs. Modal has its own monthly credit budget (`HOOKYARD_MODAL_MONTHLY_USD`, default the $5 free credit, x3 for Modal's meter), checked before every Modal call; over it, presenter jobs wait (`waiting_for_gpu_budget`).
- A live post is never sent inside a database transaction and never resent after an unknown outcome: it is reconciled with the platform or set to `needs_check`.
- The deterministic claims gate is the first line of defence and must catch the reviewer's adversarial set on its own; the LLM reviewer can only reject or confirm, and its absence approves nothing (the owner can approve unreviewed lines on a `claims_review` card).
- The product starts the engine through a `pipeline.start_brief` job (dashboard button), run by `engine-run.yml` every 6 hours; `engine-tick.yml` runs every 3 hours to save Actions minutes; the daily trend scan writes to the live database.

