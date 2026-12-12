# Hookyard

A white-label AI short-video studio. One brand brief goes in; finished vertical videos, ready for TikTok, Reels and Shorts, come out. Eight departments of named AI workers do the work (trend research, scripts and hooks, AI creators, voice, edit, variants, publishing, testing). Nothing posts and no ad money moves without a human tap, and everything runs in sandbox mode by default.

Full plan: [docs/PLAN.md](docs/PLAN.md) (short version: [docs/PLAN-simple.md](docs/PLAN-simple.md)). Status: [docs/PROGRESS.md](docs/PROGRESS.md).

**Licence:** all rights reserved for now (no licence has been chosen; viewing the code does not grant permission to use, copy or redistribute it).

## Layout

| Path | What it is |
|---|---|
| `engine/` | Python 3.11+ package `hookyard_engine`: config, plug-in interfaces and registry, Postgres job queue, worker, claims checker, the eight departments |
| `plugins/` | Plug-in implementations, one sub-package per slot: `brain voice avatar render storage publish ads trends`. Each has a `stub` (offline, deterministic); `brain` also has `gemini`; `voice` has `kokoro` and `modal_kokoro`; `avatar` has `modal_presenter`; `storage` has `modal_volume` |
| `brands/` | Brand kit files loaded by `python -m hookyard_engine.brands load` |
| `assets/presenters/` | Synthetic presenter portraits for the free CPU route, each with a JSON record of how it was made |
| `db/migrations/` | SQL schema, `001` to `008` (`008_acceptance_safety.sql`: sandbox stamp on approvals, idempotent publishing, GPU wait state) |
| `gpu/` | Modal apps (voice, presenter faces, talking presenter engines, file server) and the Modal spend guard (M3); see `gpu/README.md` |
| `render/` | Placeholder for the video recipes (M4) |
| `ci/` | Scripts used by the GitHub Actions workflows |
| `docs/` | Plan, plain-words plan, progress log |
| `tests/` | pytest suite |
| `apps/map/` | The web dashboard (built on a separate branch) |

## Settings (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `HOOKYARD_<SLOT>` e.g. `HOOKYARD_BRAIN=gemini` | `stub` | Which plug-in fills the slot |
| `HOOKYARD_SANDBOX` | on | While on, publish and ads plug-ins refuse live calls and record what they would have done |
| `HOOKYARD_COST_CAP_USD` | `0` | Monthly cash cap (UTC calendar month, from `cost_ledger`). Every live action that can spend money (Meta ad test, budget increase) counts its MAXIMUM possible spend against it and books it before it runs; at 0 nothing that spends money runs, whatever sandbox and approvals say |
| `HOOKYARD_MODAL_MONTHLY_USD` | `HOOKYARD_MODAL_FREE_CREDIT_USD` (`5`) | Modal credit budget per calendar month, checked before every Modal call against this month's Modal ledger x `HOOKYARD_MODAL_METER_FACTOR` (`3`, Modal's meter ran ~3x our estimates in M8). Can never exceed free credit + the cash cap. Over it, presenter jobs wait in `waiting_for_gpu_budget` |
| `HOOKYARD_MODAL_PAUSED_UNTIL` | - | `YYYY-MM-DD`: no Modal call before that day (engine-run.yml defaults it to `2027-01-01` because Modal's own cycle limit was reached in Dec 2026) |
| `HOOKYARD_PUBLISH_VISIBILITY_S` | `120` | Heartbeat timeout of a live post in `publishing`; after it, another worker reconciles the post (asks the platform), it never resends |
| `HOOKYARD_RUN_HOOKS`, `HOOKYARD_RUN_BASE_VIDEOS`, `HOOKYARD_RUN_VARIANTS`, `HOOKYARD_RUN_MAX_SCRIPTS` | `50`, `1`, `20`, `8` | Size of the batch a `pipeline.start_brief` job starts |
| `HOOKYARD_GEMINI_MODEL` | `gemini-3.5-flash-lite` | Model for the `gemini` brain |
| `HOOKYARD_GEMINI_JSON_STYLE` | `auto` | `response_format`, `legacy`, `prompt` or `auto` (see PROGRESS) |
| `HOOKYARD_GEMINI_FALLBACK_MODELS` | `gemini-3.7-flash,gemini-3.1-flash-lite` | Used when the main model keeps failing; `none` turns it off |
| `HOOKYARD_LLM_MAX_CALLS` | `60` | Hard cap on LLM requests per process |
| `HOOKYARD_VOICE=kokoro` | `stub` | Kokoro-82M TTS on the local CPU (word timings included). `modal_kokoro` runs it in a Modal CPU function |
| `HOOKYARD_AVATAR=modal_presenter` | `stub` | Talking presenter on Modal. Needs `HOOKYARD_MODAL_GPU_S` (container-seconds this process may use) |
| `HOOKYARD_AVATAR_ENGINE` | `musetalk` | `musetalk`, `latentsync` or `echomimic` (see `docs/MODELS.md`) |
| `HOOKYARD_AVATAR_DEVICE` | `t4` | `t4` (GPU) or `cpu` (CPU variant apps, for an account without GPU access) |
| `HOOKYARD_STORAGE=modal_volume` | `stub` | Files in the Modal Volume `hookyard-data`, served read-only by unguessable link |
| `HOOKYARD_STORAGE_URL` | - | Base URL of the `hookyard-storage` endpoint (recorded in `status/modal-deploy.json` on `ci-status`) |
| `HOOKYARD_AVATAR=placeholder` / `dev_mix` | - | Offline cartoon presenter for development; `dev_mix` lip-syncs only the first clip on Modal (rehearsal dev mode) |
| `HOOKYARD_MODAL_MAX_USD` | `0.90` | Creators refuses to film when the estimate for the batch is above this (checked before any Modal call) |
| `HOOKYARD_MODAL_S_PER_S`, `HOOKYARD_MODAL_COLD_S` | `93.6`, `70` | Measured container seconds per footage second and cold start, used for that estimate |
| `HOOKYARD_DEVICE` | `t4` | Deploy-time only: `cpu` deploys the CPU variants of the model apps (names end in `-cpu`) |
| `YOUTUBE_API_KEY`, `META_AD_LIBRARY_TOKEN` | - | Optional. Activate the `youtube` / `meta_ads` trend sources (used by `HOOKYARD_TRENDS=auto`) |
| `GEMINI_API_KEY` | - | Needed only by the `gemini` brain. Lives in GitHub Actions secrets, never in the repo |
| `DATABASE_URL` | - | Postgres connection string (Vercel Postgres add-on) |

## Starting the engine from the product (job contract for the dashboard)

The dashboard's **Start making videos** button inserts one row into `jobs`:

| Column | Value |
|---|---|
| `type` | `pipeline.start_brief` |
| `payload` | `{"profile_id": <id>}` (optionally `"day": "YYYY-MM-DD"`) |
| `profile_id` | the profile's id |
| `idempotency_key` | `start_brief:<profile_id>:<YYYY-MM-DD>` (UTC day), so a double click or a second click the same day starts nothing new; insert with `on conflict (idempotency_key) do nothing` |
| `status` | `queued` (the default) |

The next `engine-run.yml` run (every 6 hours, or its Run button) picks it up: it reads the profile's newest brand kit and
queues the first stage (`trends.scan`) for a batch salted with the day, so each day gives a new batch from the same
brief. Its `result` is `{"started": true, "first_job": <id>, "day": ...}`, or `{"started": false, "reason": "no brand kit"}`.

States the dashboard can show:
- `jobs.status = 'waiting_for_gpu_budget'` (also `result.state` and the start of `last_error`): presenter filming is parked
  until the Modal monthly budget allows it; `engine-run.yml` releases these jobs when it does.
- `posts.state = 'needs_check'` (`posts.check_reason`): a live post whose outcome is unknown; the owner checks the account.
- Approval kinds: `post_batch` (organic posts only, `payload.spends_money = false`), `ad_test` (the paid test:
  `daily_usd_each`, `total_daily_usd`, `hours`, `max_total_usd`, `unit = "per_day"` for the daily figures, `summary`),
  `budget_move` (`extra_usd` and `extra_usd_per_day` per day, `max_total_usd` in total, `pauses`, `unit = "per_day"`,
  `summary` that names the pauses), `claims_review` (hook lines the LLM reviewer gave no verdict for; approving approves
  exactly `payload.hook_ids` unless `payload.decision` is `reject`/`not_yet`).
- `approvals.given_in_sandbox` is stamped by the database (trigger, migration 008) from the global setting
  `sandbox_state` (`{"on": bool, "off_since": ...}`); the Map's sandbox badge should read that setting, not only its own
  environment variable. Turning sandbox off: `python -m hookyard_engine.sandbox_state off --i-understand-this-allows-live-posting`
  (plus `HOOKYARD_SANDBOX=0` on the runner); approvals given before that need to be given again (renewals are created).

## Make a video for a brand (free route, no Modal)

1. Put the brand kit in `brands/<slug>.json` (format: `brands/sample-spec-test.json`, a fictional brand; `spec_test: true` plus a `spec_note` for
   a private third-party brand spec test). Kits are read from the directory in `HOOKYARD_BRANDS_DIR` if set, else `./brands`;
   a video workflow also accepts a slug whose profile already exists in the database (no kit file needed). Load or update it by hand with
   `PYTHONPATH=engine:. python -m hookyard_engine.brands load brands/<slug>.json` (idempotent by slug, real data: `is_demo` false).
2. Read the script first (a few runner-minutes): on branch `real-video-cpu` write `ci/triggers/make-video` as
   ```
   <slug>
   nonce=r1
   mode=script
   ```
   and push. `status/make-video-script.json` on `ci-status` holds the hooks (approved and rejected, with reasons) and the
   scripts; the best approved one is `chosen`.
3. Make the video: same file with `mode=full` (same nonce = same batch, so the script you read is the one filmed). The
   `make-video` workflow films the presenter on GitHub Actions CPU runners (MuseTalk 1.5, `local_musetalk`), one matrix job
   per shard of clips, then edits, makes the hook variants, and pushes `real/<slug>/` (mp4s and a contact sheet) to the
   `samples` branch and `status/make-video.json` to `ci-status`. It refuses before filming when the estimate for one video
   is over 350 runner-minutes. Weights come from `actions/cache` (`hk-musetalk-weights-v1`, about 3.8 GB).
4. A spec-test profile is never scheduled, published or advertised: the adapter guard refuses it in every mode
   (`SpecTestRefused`), and its videos carry a second permanent label and the kit's disclaimer.

Settings for this route: `HOOKYARD_AVATAR=local_musetalk` (or `auto`: Modal when configured and within budget, else
this route, instead of parking in `waiting_for_gpu_budget`), `HOOKYARD_MUSETALK_DECODER=taesd|full`,
`HOOKYARD_STORAGE=repo_samples` (`HOOKYARD_STORAGE_DIR`, `HOOKYARD_SAMPLES_DIR`, `HOOKYARD_SAMPLES_FOLDER`).

## Voices (free CPU routes) and the read director

`HOOKYARD_VOICE` picks the voice plug-in (default: `stub` offline; **`gemini_tts`, voice Sulafat, in make-video and engine-run since branch `quality-v2`**; it falls back to `kokoro_directed`, `af_heart`, and says so):

| Plug-in | What it is | Cost on a 2-vCPU runner (25 s of speech) | Built-in voices |
|---|---|---|---|
| `kokoro` | Kokoro-82M, one take of the whole script (today) | seconds | 12 US/UK, women and men |
| `kokoro_directed` | Kokoro through the read director, livelier voices first; style `natural` = `af_heart` (top-graded American voice), even speed, beats read as one text | seconds | af_bella, af_heart, af_sarah, bf_isabella (women), am_puck, am_fenrir (men) |
| `chatterbox_turbo` | Chatterbox-Turbo 350M (MIT) through the director | a few minutes | one built-in woman's voice |
| `chatterbox` | Chatterbox 500M (MIT) with `exaggeration` / `cfg_weight`, through the director | several minutes | one built-in voice (sounds like a man) |
| `qwen3tts` | Qwen3-TTS 0.6B CustomVoice (Apache-2.0) through the director | several minutes, needs about 6 GB of RAM | vivian, serena (women), ryan, aiden (men) |
| `chatterbox_female` | Chatterbox 500M on a reference clip we synthesise with Kokoro `af_heart` (no real person's voice); styles `calm`, `lively` | 15 to 25 minutes (CPU) | one synthetic American woman |
| `gemini_tts` | Google Gemini speech models, free tier (hosted, **about 10 requests a day**); the whole script AND the alternative hook lines in ONE request, cached, capped (8 a Pacific day by default), falls back to `kokoro_directed` `af_heart`; needs `GEMINI_API_KEY` | seconds, no CPU; $0 free, about 0.6 cent a clip if paid | Sulafat, Aoede, Achird, Leda, Zephyr, Kore, Callirrhoe, Laomedeia, Vindemiatrix (women) |

The **read director** (`engine/hookyard_engine/direction.py`) prepares the script for any directed plug-in: one sentence at a time,
short gaps inside a beat and a real pause between beats (longer after the hook and before the call to action), spoken forms
(contractions, numbers, "lumavale.example" -> "Loo-ma-vale dot example"), a brighter and faster hook with its key word marked where the model
can take a mark, a slower clear call to action, and the brand kit's `pronunciations` (`"pronunciations": {"Lumavale": "Loo-ma-vale"}`
in `brands/<slug>.json`). Models that cannot be sped up (Chatterbox, Qwen3-TTS) get their pauses fitted to the read window
instead, and the edit stage keeps the pauses (`voice_pauses` in the job payload). Settings: `HOOKYARD_VOICE_STYLE=neutral|expressive|natural|calm|lively`
(default `expressive`), `HOOKYARD_VOICE_SEED` (default 7; the same seed, text and machine give the same audio).
Word timings come from the same whisper.cpp alignment the edit stage uses. Models, licences and measurements: `docs/MODELS.md`
("Voice") and `docs/PROGRESS.md` ("Voice, expressive route"). The latest A/B set for listening (American women's voices, a neutral script for the sample brand) is `voice-ab3/` on the `samples` branch; numbers in `status/voice-ab3.json` on `ci-status`. `ci/triggers/voice-ab2` on branch `voice-natural` runs `.github/workflows/voice-ab2.yml`.

**Presenter with head motion (`local_motion`, the default free presenter since branch `presenter-motion`).** The MuseTalk
route only redraws the mouth of a still photo. `local_motion` (`gpu/motion_local.py`, Ampixa talkinghead, Apache-2.0: a
distilled Ditto + LivePortrait) animates the whole head from the voice: head turns and nods, blinks, brows, and a
clearly opening mouth; shoulders and background stay still. Body chunks are pieces of ONE motion timeline computed from
the whole voice track, so parallel film jobs join without a jump. Settings: `HOOKYARD_MOTION_RENDERER=full|realtime` (default **full** since `quality-v2`: sharper, about 3x the compute),
`HOOKYARD_MOTION_HEAD` (head-motion strength, default 1.0), `HOOKYARD_MOTION_GESTURES=auto|none`,
`HOOKYARD_MOTION_WEIGHTS` (default `~/hk-models/talkinghead`, about 250 MB (full) or 170 MB (realtime) from Hugging Face at a pinned revision,
downloaded in the job; no Actions cache needed). `HOOKYARD_AVATAR=auto` picks Modal when allowed, else `local_motion` when
its package and weights are present, else `local_musetalk`; `HOOKYARD_AVATAR_FREE=musetalk|motion` forces one. In the
make-video trigger file: `presenter=auto|motion|musetalk` (default auto = motion). `mode=remake` + `remake=<ci/remakes/name>`
re-films an approved script with the same voice WITHOUT the database (no rows, no LLM) and adds the new file next to the
old one on `samples`. Bake-off: `presenter-ab.yml` (trigger `ci/triggers/presenter-ab.json`), measures in
`ci/presenter_metrics.py` (proxies).

## Run the tests

```
pip install pytest "psycopg[binary]>=3.1"
python -m pytest -q                      # no database: queue and pipeline tests are skipped
DATABASE_URL=postgresql://user:pass@host/db python -m pytest -q   # everything
```

The database tests create and drop their own temporary schema, so they are safe to point at a spare database. Do not point them at production data.

Run the worker against a database that already has the migration applied:

```
python -m hookyard_engine.worker --drain     # run all due jobs, then exit
```
(with `PYTHONPATH=engine:.` when running from the repo root).

## CI

- `.github/workflows/ci.yml` runs the tests on every push (Postgres service container) and writes `ci/<branch>.json` to the `ci-status` branch.
- `.github/workflows/pipeline-smoke.yml` runs trends then scripts on the real Gemini brain for a fictional demo brand and writes `status/pipeline-smoke.json` and `status/pipeline-sample.json` to `ci-status`.
- `.github/workflows/modal-deploy.yml` deploys the Modal apps in `gpu/` (Run button, or push a change to `ci/triggers/modal-deploy.json`). Writes `status/modal-deploy.json`.
- `.github/workflows/m3-bakeoff.yml` runs one bake-off candidate with a container-seconds budget (Run button, or push a change to `ci/triggers/m3-bakeoff.json`). It reserves the worst case on the spend ledger first (`status/modal-ledger.json`, M3 cap $3, refuses past it), then writes `status/m3-bakeoff.json` and `status/m3-capacity.json`, and pushes sample media to the `samples` branch under `m3/`.
- `.github/workflows/m8-rehearsal.yml` runs one brief through every real stage (dev mode in a throwaway schema, real mode on the live database under the `m8-rehearsal` demo profile) and writes `status/m8-rehearsal.json`; samples under `m8/` on `samples`.
- `.github/workflows/engine-tick.yml` runs a bounded worker every 3 hours (once on `main`) so approvals made on the Map are acted on; publishing and testing jobs only, no Modal or Gemini keys, sandbox on.
- `.github/workflows/engine-run.yml` runs every due pipeline job on the live database every 6 hours (once on `main`), within 25 minutes, 200 jobs and 30 Gemini calls per run; Modal only when the monthly Modal budget and `HOOKYARD_MODAL_PAUSED_UNTIL` allow it. Writes `status/engine-run.json`.
- The daily `trends-daily` job in `pipeline-smoke.yml` adds trend rows to the live database for every real profile with a brand kit.
- `.github/workflows/verify-secrets.yml` checks the GitHub Actions secrets work and writes `status/verify-secrets.json` to `ci-status`.

## Public repo safety

- No workflow uses `pull_request`, `pull_request_target` or `workflow_run`. Every workflow starts only from `push` (to a named branch or on a trigger file), `schedule` or `workflow_dispatch`, so a fork or a pull request from a stranger never runs with this repository's secrets, and only people with write access can start one that writes to the `ci-status` or `samples` branches.
- Every workflow declares `permissions` (`contents: write` is needed to write the status and sample branches; `actions: read` for make-video). Secrets are read only in workflows that start from the triggers above; nothing prints them.
- Recommended repository settings: Actions > "Fork pull request workflows from outside collaborators": require approval for all; keep the default token read-only for workflows that do not declare permissions; protect `main` (reviews required) so a schedule cannot run changed code unreviewed; keep secrets as repository or environment secrets, never in files.
- The `ci-status` and `samples` branches are public too: they hold run summaries and sample videos (no secrets, error text is scrubbed). Third-party brand kits are never committed: put them in a private directory and point `HOOKYARD_BRANDS_DIR` at it. The only brand kit in this repo is the fictional `brands/sample-spec-test.json`.
- Account names in the docs are placeholders (`<owner>`, `<vercel-team>`, `<modal-workspace>`).

## Choosing voice and presenter, and what a video costs (quality-v2)

The owner's pick after two rounds of A/B clips: **voice A = Gemini TTS `Sulafat`** with a warm, upbeat American woman's style note, and the **moving presenter** (`local_motion`, Ampixa talkinghead on a CPU) with the sharper **`full` renderer**.
Those are the defaults of `make-video` and `engine-run`. Change them in `ci/triggers/make-video` (second line onwards, `key=value`):

| Line | Values | Default |
|---|---|---|
| `voice=` | `gemini_tts`, `kokoro_directed` (natural style, `af_heart`), `kokoro` | `gemini_tts` |
| `presenter=` | `auto` (= motion), `motion`, `musetalk` (mouth only, fallback) | `auto` |
| `renderer=` | `full`, `realtime` (about a third of the compute, softer) | `full` |
| `gemini_daily=` | most Gemini speech requests per Pacific-time day | `8` (the free tier is reported to allow about 10) |
| `gemini_seed=2026-12-12:2` | requests already used that day by something outside the ledger | none |
| `max_minutes=` | refuse to film above this runner-minute estimate | `150` |
| `samples=` | folder on the `samples` branch | `real/<slug>` (replaced by a normal run) |
| `mode=` | `script` (read the script first), `voice` (script + voice, one request at most, no filming), `full`, `remake` | `full` |

Outside the trigger file: `HOOKYARD_VOICE`, `HOOKYARD_GEMINI_VOICE`, `HOOKYARD_GEMINI_TTS_STYLE`, `HOOKYARD_GEMINI_TTS_DAILY`, `HOOKYARD_GEMINI_LEDGER`,
`HOOKYARD_TTS_CACHE_DIR`, `HOOKYARD_MOTION_RENDERER`, `HOOKYARD_AVATAR` (`auto` = Modal if allowed, else motion, else MuseTalk). `engine-run` reads the repository variables `HOOKYARD_VOICE` and `HOOKYARD_GEMINI_TTS_DAILY`;
it still films only on Modal (parked while Modal is paused): filming on free runners is `make-video`.

**Cost of one video** (measured, run 48976790950 for the first pass, sample brand, 30.1 s of footage: base 23.9 s plus two hook clips):
- Gemini speech requests: **1 per video** however many hook variants it has (the script and the alternative hook lines go in one request and the take is cut afterwards). A retry after a 503 or a short 429 counts as another request; a re-run of the same script costs 0 (cached speech, kept between runs by `actions/cache`; the re-edit run used 0). The script writer's text calls are a separate Gemini quota (8 calls in that run, model `gemini-3.5-flash-lite`).
- Runner minutes (billed, rounded up per job): prepare 2, film 69 (two runners, 39 and 30 minutes; `full` renderer, 131 compute seconds per footage second on average, 108 to 153 depending on the runner), finish 4: **75 minutes per video**, about 45 minutes of wall-clock. A re-edit from kept clips (`reuse_clips_run=`) costs about 6. The `realtime` renderer is about a third of the film time. Runner minutes are free on this public repository.
- **Weekly capacity.** The daily request cap is the limit that bites first: at 8 requests a day (`gemini_daily`) and 1 per video, **8 videos a day, 56 a week** (70 a week at the full 10 a day the free tier is reported to allow). That is 600 runner-minutes a day, free here; GitHub allows 20 concurrent jobs on a public repository, so two film jobs per video fit easily. With a private repository (2,000 free minutes a month) the same video would allow only about 26 a month. These are upper bounds from one measured video; whether every variant passes its gates is not assumed (see PROGRESS "quality-v2": one of two variants failed a join check).
