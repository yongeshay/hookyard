# Hookyard Map (`apps/map`)

Milestone M1: the live dashboard ("the Map"). It runs on demo data, or on the real Postgres database (M1b) when `DATABASE_URL` is set.
M7 added Tour mode, the finished phone Approve screen (installable), real video players, the Connect page and the status strip.

```
npm install
npm run dev      # http://localhost:3000
npm run build && npm start
npm run lint
npm test         # vitest: data layer, providers, owner gate, tour machine, approve reducers, media URLs, token helper
# Postgres provider tests need a local database with migrations 001 to 008 (they build their own schemas) and are skipped without one:
HOOKYARD_TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/hookyard npm test
```

Deploy on Vercel with root directory `apps/map`.

## Routes

| Route | What it is |
|---|---|
| `/` | The Map: inputs, 8 departments around the agent hub, this week, agent log, made this week |
| `/#dept=<id>` | Opens a department detail panel (`trends`, `scripts`, `creators`, `voice`, `edit`, `variants`, `publishing`, `testing`) |
| `/?tour=1` | Starts Tour mode (see below). Also `&beat=N`, `&paused=1`, `&layout=portrait`, `&motion=reduce` |
| `/approve` | Phone-first approvals: Approve / Not yet / Review, optimistic, installable as a home-screen app |
| `/connect` | Owner only: one card per platform (TikTok, Instagram Reels, YouTube Shorts, Meta Ads) with state and next steps |
| `/api/connect/<provider>` | POST. **Placeholder**: answers 501, starts no OAuth flow, accepts no credentials |
| `/manifest.webmanifest`, `/icon/192`, `/icon/512`, `/icon/maskable`, `/apple-icon` | Web-app manifest and icons drawn in code (`lib/mark.tsx`); open before sign-in |
| `/profiles/new` | New brand profile form |
| `/settings` | White-label settings (app name, logo text and mark, accent, theme), applied live; with a database, a Save button stores them |
| `/login` | Owner sign-in (only when `HOOKYARD_OWNER_PASSCODE` is set) |
| `/api/login`, `/api/logout` | Form posts behind the sign-in page |

Query `?theme=dark` forces the dark theme. `window.hookyard.openDepartment(id)` and
`window.hookyard.closeDepartment()` drive the detail panels; `useStore().openDepartment` does the same in React.

## Tour mode

"Play tour" on the Map runs a 46.4 s walkthrough of the active profile's own data, in the 11 beats of the scene log
(`docs/PLAN.md` section 1). Beats and durations are in `lib/tour/beats.ts`; the state machine (pure, tested) is
`lib/tour/machine.ts`; the overlay is `components/Tour.tsx`.

| # | Beat | Shows | Duration |
|---|---|---|---|
| 1 | open | whole map, scaled to fit | 3.0 s |
| 2 | map | whole map, counters running | 2.0 s |
| 3 | trends | Trend Research panel | 6.0 s |
| 4 | scripts | Scripts and Hooks panel | 6.0 s |
| 5 | creators | AI Creators panel | 5.0 s |
| 6 | finished | Edit panel: "before → now" videos pill, two scrolling rows of clips (Voice + Edit) | 5.0 s |
| 7 | variants | base video and its 20 variants side by side with hook text | 6.0 s |
| 8 | publishing | Publishing panel | 3.0 s |
| 9 | testing | Testing table | 4.0 s |
| 10 | approve | phone card with what waits for you | 4.0 s |
| 11 | close | whole map, closing call to action | 2.4 s |

- **Captions** are in one editable file, `lib/tour/captions.ts` (Hookyard's own wording). `{tokens}` are filled from
  `tourFacts()` in `derive.ts`; a beat without data shows its `empty` line instead of numbers. White-label settings
  "Tour opening line" and "Tour closing line" (`/settings`, stored as `tour_opening` / `tour_closing`) replace the first
  and last captions.
- **Counters** ("This week") roll from the previous to the current real value; with a database the tour asks the server
  for fresh numbers every 15 s. The finished-videos pill rolls from the count before the newest batch to the count now
  (`week.finishedBefore`). Counters carry the same tags as the Map ("simulated", "sandbox: not spent"), and captions say
  "this week" with the date range.
- **Controls**: pause/resume, previous/next, a progress bar with one marker per beat (each a button), 9:16 toggle, Exit.
  Keys: Space or K, arrows, Home, Esc. With reduced motion (or `&motion=reduce`) nothing animates and the tour only
  moves when you press Next.
- **Testing hooks**: `window.hookyard.tour.goTo(beat)` (1 to 11, or a beat id; starts the tour paused if it is not
  running), `.state()`, `.start()`, `.play()`, `.pause()`, `.next()`, `.prev()`, `.exit()`.
- **Record layout** `?tour=1&layout=portrait`: on a narrow window the caption sits on top and the controls at the bottom;
  on a wide window the tour runs in a centred 9:16 frame (an iframe of the same page, so it lays itself out like a
  phone) and `window.hookyard.tour` forwards to the frame. In portrait the band is taller, the caption is clamped, the
  figures shrink, the whole-map beat is held at a legible scale (it may be cut off at the bottom), and the Variants beat
  shows five tiles per row.

## Approve screen

Cards for the engine's four approval kinds, money first: budget proposals (`budget_move`), ad tests (`ad_test`), post
batches (`post_batch`) and claims checks (`claims_review`). A tap moves the card at once (`lib/approve-state.ts`); with a
database the write follows, and a failed write puts the card back with the error.

Every card has an "Approving authorises" block (`lib/approvals.ts`, `approvalAuthorises`) that says exactly what the tap
allows, using only what the approval payload states (a missing field gets a plain "does not state ..." line, never a guess):

- **Start an ad test** (`ad_test`, its own card): number of variants, `daily_usd_each`, `total_daily_usd`, `hours` and
  `max_total_usd`, then "Approving this allows up to $<max_total_usd> of ad spend." In sandbox it says instead that nothing is
  spent and the approval will not carry over to live mode.
- **Post batch** (`post_batch`): organic posts only (per platform, one variant per account). It never starts or pays for an
  ad test; the card says so.
- **Budget** (`budget_move`): `extra_usd_per_day` (older rows: `extra_usd`) per day for each named winner, `max_total_usd` as
  the most it can cost in total, the `unit` (anything other than per day is called out), and that it also **pauses the losing
  ads**, listed one by one with the budget they free up (from `moves`; `pauses: 0` means none).
- **Claims check** (`claims_review`, created by the engine with `payload.hook_ids`, `payload.lines` and `payload.reason`): the
  lines in question are shown. Approve writes `payload.decision = "approve"` and state `approved`; Not yet writes
  `payload.decision = "not_yet"` and state `not_yet`; Bring back removes the decision. The engine
  (`scripts.claims_review_approved`) reads that word. There is no Reject button: Not yet keeps the lines out.

While sandbox is on, each card says nothing is posted or spent and that the approval **will not carry over to live mode**.
That statement is a fact: since engine migration 008 a database trigger stamps `approvals.given_in_sandbox` (from the
global setting `sandbox_state`) and `decided_at` whenever a decision is written, whoever writes it. **The Map never writes
either column and no longer feature-detects `given_in_sandbox`; it only reads it.** Approved rows show "given in sandbox"
(with "Sandbox approvals never authorise live actions"), "given live", or, when the column is null (decided before 008),
"sandbox (before the record)", which the engine also treats as sandbox. The decision also writes the engine's follow-up job
with the engine's own key and payload (`publishing.post_approved` and `publishing.ad_test_approved`,
`{approval_id, video_id}`); the engine's guard refuses any live action for an approval given in sandbox. Rows flagged
`is_demo` or `is_simulated` are labelled wherever their numbers appear; `is_simulated` is still feature-detected through
`information_schema` (cached for 60 s).

## Sandbox state (the badge, the strip, every "sandbox: not spent" label)

The source of truth is the global setting `sandbox_state` in `settings` (`profile_id` null, value `{"on", "off_since",
"changed_at"}`), read exactly as `engine/hookyard_engine/sandbox_state.py` reads it: only `on: false` **with** a readable
`off_since` is off; anything else is on (fail closed). `lib/data/sandbox.ts` resolves it per request:

- the SANDBOX badge, the status strip, every sandbox tag and every approval sentence follow that setting (`snapshot.mode`);
- `HOOKYARD_SANDBOX` on this site is used only when the database has **no** `sandbox_state` row (a database before 008);
- when both are known and say different things, a warning banner (`components/SandboxWarning.tsx`) appears under the header
  and on the Approve screen, and the status strip says "switches disagree". A live action needs both switches off (the
  database setting and `HOOKYARD_SANDBOX=0` on the engine runner), so nothing goes live while they differ. Turning sandbox
  off: `python -m hookyard_engine.sandbox_state off --i-understand-this-allows-live-posting`, and set `HOOKYARD_SANDBOX=0`
  on the runner (and here, to clear the banner).

## Video tiles and the player sheet

A tile plays the real file when its row has a media URL (`variants.meta.public_url`, `meta.media_url`, then
`storage_uri`): muted preview on hover or focus (first tap on touch), full player in a sheet with the script, hook
letter, gate results and the AI-presenter flag. Media URLs are untrusted: `lib/media.ts` lets only plain `http(s)` URLs
through (no credentials, no markup characters) and they are only ever used as `src`. Anything else (for example
`stub://...`) keeps the generated placeholder tile. If the URL is on the Modal file endpoint (`...--hookyard-files.modal.run`)
and the file fails to load, the tile and the sheet say "preview unavailable: GPU provider credit used up" (other hosts get
a generic "preview unavailable"). The Variants base tile plays the base video's own file, not a variant's.

## Connect page and platform tokens

`/connect` shows one card per platform: not connected / connected / needs audit / token expired (from the view
`connect_accounts`, migration 007, over the 006 tables `platform_accounts`, `ad_accounts` and `platform_credentials`),
what to do next, and the official URLs. The Connect button calls the placeholder
route above: no OAuth flow starts and no form asks for a password or token. When OAuth is built, tokens will be stored
with `lib/tokens.ts` in `platform_credentials` (with `key_version`): AES-256-GCM (Web Crypto), key from
`HOOKYARD_TOKEN_KEY`, bound to provider, profile and account as additional data; without the key it refuses to store
anything.

## Status strip

Always visible at the bottom: sandbox on/off and where that comes from (database setting, or `HOOKYARD_SANDBOX` when there is none); GPU spend this month (sum of `cost_ledger` rows with slot `avatar`,
`voice`, `gpu` or `lipsync`) against `HOOKYARD_COST_CAP_USD`; queue depth (jobs queued or running); last engine heartbeat
(newest `agent_log` line); weekly capacity from the global setting `engine_weekly_capacity` (a number, or
`{"videos": n, "measured_at": "...", "note": "..."}`) once the engine records it. Missing values say "not measured yet".

## Environment variables

| Variable | Where | Meaning |
|---|---|---|
| `DATABASE_URL` | Vercel (injected by the Neon integration) | Pooled Postgres URL. Server side only; never sent to the browser, never logged. |
| `HOOKYARD_DATA_PROVIDER` | optional | Set to `demo` to force demo data even when `DATABASE_URL` is set. |
| `HOOKYARD_OWNER_PASSCODE` | Vercel, set by the owner | Turns on the owner gate (below). Use a long random value (16+ characters). |
| `HOOKYARD_SANDBOX` | optional | Fallback only: used for the SANDBOX badge and the wording of approvals when the database has no `sandbox_state` setting; otherwise the setting wins and a difference raises the warning banner. Read like the engine does: on unless `0`, `false`, `no` or `off`. |
| `HOOKYARD_COST_CAP_USD` | optional | Cap shown next to GPU spend in the status strip (default 0). |
| `HOOKYARD_TOKEN_KEY` | Vercel, set by the owner (later) | 32 random bytes, base64 (`openssl rand -base64 32`). Encrypts platform tokens. Without it no token can be stored. |
| `HOOKYARD_TEST_HOURS` | optional | Length of an ad test in hours, as the engine reads it (default 48). Used only if no `ad_test` approval carries `hours`. |
| `HOOKYARD_TOKEN_KEY_VERSION` | optional | Integer stored with each ciphertext (default 1); bump it when the key is rotated. |

Provider selection: Postgres if `DATABASE_URL` is set and `HOOKYARD_DATA_PROVIDER` is not `demo`; otherwise demo.
(`HOOKYARD_DATA_PROVIDER=postgres` without a `DATABASE_URL` therefore also gives demo data, with the DEMO DATA badge.)

## Access control (the site is public)

| Mode | Who sees what | Writes |
|---|---|---|
| Demo provider (no database) | Everyone sees the fictional demo brands. | Browser-only, as before. |
| Postgres, `HOOKYARD_OWNER_PASSCODE` **not set** | Read-only. Only `is_demo` profiles are listed; a real brand's rows are never read. A notice says so. | None. New profile, Save settings, Approve, Not yet and picking presenters are disabled in the UI and refused by the server. |
| `HOOKYARD_OWNER_PASSCODE` **set** (any provider) | Every page and API route needs a session. Anonymous visitors are redirected to `/login` (API calls get 401). | After sign-in: everything, including real brands. |

How the gate works: `proxy.ts` checks a signed, http-only session cookie (`hk_session`, HMAC-SHA256 keyed from the passcode,
7 days, `SameSite=Lax`, `Secure` on https). Changing the passcode signs everyone out. The passcode is compared in constant
time (both sides hashed first) and is never logged or stored. Failed logins are throttled **per client**: the key is the
address Vercel reports (`x-vercel-forwarded-for`, then `x-real-ip`, then the first `x-forwarded-for` entry, then a hash of
the user agent). Three free tries, then a wait of 5 s that doubles on each further failure up to 15 minutes; a client is
forgotten an hour after its last failure and a success clears it. There is no global lockout, so one attacker cannot lock the
owner out. The counters live in the memory of one server instance: on serverless hosting every cold start and every parallel
instance has its own counters, so this slows a single guesser but is not a hard guarantee, and a forged header could pick
another key. Choose a long passcode (16+ random characters); for a real limit put a shared store or the host's firewall in
front. The passcode comparison stays constant-time. Every server action re-checks access itself, so the proxy is not the only guard.

If the database is unreachable the app shows a plain error panel (no connection details). If it is reachable but has no
profiles it shows an empty state with a "New profile" button (owner only).

## This week, finished videos and labels

- **"This week" is a real window**: Monday 00:00 to the next Monday in the profile's time zone (brand kit `extra.timezone`,
  an IANA name; default UTC), computed DST-safe in `lib/data/week.ts`. Every weekly figure and "Made this week" use it,
  and the date range is printed ("Mon 7 Dec to Sun 13 Dec (UTC)"). An **All time** toggle switches the figures and the wall.
- **Videos made = finished videos = base videos + their variants**; both parts are shown ("62 base + 1,240 variants").
  Text such as "each finished in N hook versions" is derived from the data.
- **Tags next to numbers**: "simulated" for ad stats flagged `is_simulated`, "sandbox: not spent" for budget moves made in
  sandbox, "sandbox: not posted" for queued posts. "Spend moved" is a per-day amount ("a day approved") and shows real and
  sandbox amounts on separate lines when both exist; the Testing view states the budget unit.
- **Inputs** are derived from outputs: the Trends chip says "built-in list, not live" while the trends come from the built-in
  seed list (no trend source or real evidence); Ad account is connected only if an ad account exists; Video library only if the
  brand kit has media. Trend evidence links are shown only if they are plain http(s) (`rel="noopener noreferrer"`), else the
  row says "seed".
- **Music** is off unless the brand uploads and confirms a track; the Edit text reads `videos.meta.music` and never claims
  royalty-free music. The test window shown is the approval's `evidence_hours`, then `HOOKYARD_TEST_HOURS`, else not shown.
- **Voice** department: the voices cast per presenter (from `voice_tracks`, with `avatars.meta.voice_group`) and whether word
  timings exist (`videos.meta.words`).

## Start making videos

The owner sees a "Start making videos" button on the Map (disabled with a reason when read-only, in demo, or with no brief). It
inserts one `jobs` row: type `pipeline.start_brief`, payload `{"profile_id": <id>}`, status `queued`, idempotency key
`start_brief:<profile_id>:<YYYY-MM-DD>` (a second tap the same day does nothing). The state next to it comes from `jobs`
and `agent_log` (`lib/data/pipeline.ts`): queued, running at stage X, waiting for your approval, and "Waiting: GPU budget used
up this month" when `jobs.status` is `waiting_for_gpu_budget` (migration 008, read first), else when `result.state`,
`payload.state` or the start of `last_error` says so (older rows), failed, done.
The engine must handle the job type; the Map only queues it.

## Demo mode and `ci/seed_demo.py`

Demo data matches the real engine: 23 agents (named by role), trends as the built-in list (no numbers), music off, nine demo
accounts (three per platform), one organic post per account per base video, the 20 variants of each released base going to
ad tests, ad stats all flagged simulated, per-day budget approvals with pauses. The demo's 62 base videos are demo data; they
do not claim the engine's capacity. `ci/seed_demo.py` is idempotent: it stores `demo_seed_version` in `settings` and does
nothing when it is current; when the version is older (or with `--reset`) it deletes the child rows of that one demo profile
(refusing a profile that is not `is_demo`), keeps the profile id and reseeds it. Other profiles are never touched.

## Data layer (`lib/data/`)

- `types.ts`: every shared type, plus the `DataProvider` interface:
  `getSettings`, `listProfiles`, `getMapSnapshot(profileId)`, `createProfile(input)`,
  `decideApproval(profileId, approvalId, decision)`, `saveSettings(settings)` (and, for databases, `setPresenterPicked`).
- `index.ts`: `getDataProvider()` (server only), `providerKind()` and `loadBootData()`, which never throws: it returns
  `status: "ok" | "empty" | "error"`.
- `demo.ts`: deterministic, seeded records for two fictional brands. The only place sample numbers live in code;
  every record has `isDemo: true`.
- `sandbox.ts`: reads `sandbox_state` like the engine and resolves it against `HOOKYARD_SANDBOX` (pure, tested).
- `postgres.ts`, `pg-map.ts`, `db.ts`, `validate.ts`: the database provider ("postgres" client, pooled-URL friendly),
  pure row-to-record mapping, the client and safe error text, and server-side validation of writes.
- `derive.ts`: pure functions that turn records into every figure on screen, plus `applyDecisions` for local approvals in
  demo mode.
- `catalog.ts`: static labels. It holds no figures.

Real-numbers rule: components only show values computed by `derive.ts` from provider records.

### How database rows become what the Map shows

- Agents: the engine has one worker per named role, so the Map lists one agent per role (23). Its state comes from the
  log: `running` as the latest line means working; a `waiting_for_you` line paired with an open approval of the same
  department (nearest in time) means waiting for you; otherwise idle.
- Videos: a finished video is a variant (`Hook A` to `Hook T`). Since migration 006 the engine posts one variant per
  account per base video organically (the 20 variants go to ad tests), so the per-platform counts are posts (`awaiting_approval` = ready; `queued`, `publishing`, `sandboxed`, `rate_limited` = queued; `posted`; `needs_audit`, `auth_expired`, `rejected` shown as held), "videos made" counts
  variants, and "hooks tested" counts ad tests (variant x platform). Failed posts are not counted.
- Approvals: engine kinds `post_batch`, `ad_test`, `budget_move` and `claims_review`. Budget amounts are the payload's
  `extra_usd_per_day` (else `extra_usd`); winner counts `winners`. Budget moves whose `unit` is `per_day` (or the older
  `usd per day`) count as per-day spend; anything else shows as "unit not recorded".
- Approve (post batch, ad test): sets the state (the database stamps `given_in_sandbox` and `decided_at`), writes an agent_log
  line and queues the engine's follow-up job with the key and payload the engine uses. The Map never posts or spends anything
  itself. Approve (budget): records a row in `budget_moves` (migration 003, `sandbox` from the stamped value), which is what
  "spend moved" sums. Approve (claims): sets the state and `payload.decision`. Not yet: sets `not_yet` and logs it; "Bring
  back" returns it to pending.
- Trends: rows without numbers (the seed library) show no metric; nothing is invented.
- Profiles: brief and brand kit live in `brand_kits` (`extra.brief`, also written to `extra.description` for the engine);
  allowed claims in `profiles.allowed_claims`. Inputs are connected when their data exists.

## Database setup

Migrations are applied by `ci/db_migrate.py` (tracked in `schema_migrations`, re-runnable) and the fictional demo brand is
loaded by `ci/seed_demo.py` (flagged `is_demo`, skipped if present, `--reset` rebuilds it). Both run in the `db-migrate`
GitHub workflow, which uses the `DATABASE_URL` Actions secret and reports to `status/db-migrate.json` on `ci-status`.
Edit `ci/triggers/db-migrate` and push to run it again.

In demo mode, approvals, picked presenters, new profiles and settings are kept in the browser (`localStorage`).
