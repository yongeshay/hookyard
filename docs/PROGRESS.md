# Hookyard progress

Source of truth for the plan is `docs/PLAN.md`. Update this file at the end of every milestone, after the plan check.

## Milestones

| # | Milestone | Status | Plan check |
|---|---|---|---|
| M0 | Skeleton: repo layout, plug-in registry + stubs, sandbox + cost cap, Postgres schema, job queue, eight departments on stubs, CI | Built on branch `m0-skeleton`; first CI run green (56 tests) and secrets verified | Pending |
| M1 | The Map, static + profiles | Dashboard built in `apps/map/` on demo data. **M1b** (branch `m1b-map-postgres`): the Map reads and writes the real Postgres database, owner gate, migration runner and demo seed (see "M1b notes") | Pending |
| M2 | Scripts + Trends | Built on branch `m2-scripts-trends`: real Gemini brain proven in Actions; 50 hooks across 7 angles + one script per angle group; two-stage claims check with one rewrite; real-review quote path; trends plug-ins (seed live, YouTube and Meta Ad Library parked behind keys); `pipeline-smoke` workflow | Pending (lead) |
| M2b | Scripts and Hooks quality pass | Built on branch `m2b-script-quality` (not merged): 60 to 75 word scripts with shot notes, craft-guided hooks, deterministic reviewer, demo-label fix, trigger-file smoke runs, daily trend scan | Pending (lead) |
| M3 | Voice + Creators | Built on branch `m3-voice-creators`, merged into `m8-integration` in M8. Voice (Kokoro-82M, CPU, word timings), synthetic face gallery (SDXL), talking-presenter engines MuseTalk 1.5 and LatentSync 1.5 running end to end on Modal **CPU** with SyncNet-checked lip-sync, spend guard and ledger, storage plug-in + read-only file endpoint, `modal-deploy` and `m3-bakeoff` workflows. **GPU blocked: the Modal account refuses all GPU functions (T4 and L4) until a payment method is added**, so the GPU bake-off and the GPU capacity number are not measured yet (see "M3 notes") | Pending (lead) |
| M4 | Edit | Built on branch `m4-edit-variants` (not merged): cutter, caption burner (whisper.cpp forced to the script, ASS), b-roll picker, music matcher (off by default), AI label, ten quality gates with one retry; proven in `m4-render.yml` on placeholder inputs (see "M4 and M5 notes") | Pending (lead) |
| M5 | Variants | Built on branch `m4-edit-variants` (not merged): hook swapper, 20 variants (Hook A to T) per base video, body video stream-copied, per-variant join checks, idempotent and resumable; 20 of 20 made and verified in Actions | Pending (lead) |
| M6 | Publishing + Testing | Engine side built on branch `m6-publish-testing` (not merged): publish adapters for TikTok, Instagram Reels and YouTube Shorts, Meta ads adapter, scheduler with organic rules, per-account rate limiter, Winner picker with a stated statistical rule, approval-gated Budget mover, deterministic stats simulator; proven in sandbox only (`m6-sandbox.yml`, `status/m6-sandbox.json`). Nothing has ever been sent to a platform. See `docs/PLATFORMS.md` | Pending (lead) |
| M7 | Approve + Tour | Built on branch `m7-tour-connect` (not merged): Tour mode (11 beats, 46.4 s, live data, 9:16 record layout), finished phone Approve screen (optimistic, installable), real video players, Connect page (placeholder route) and token helper, status strip; migration `007_platform_accounts.sql` (see "M7 notes") | Pending (lead) |
| M8 | Full week rehearsal | Integration built on branch `m8-integration` (M3 merged, real stages wired, `m8-rehearsal` and `engine-tick` workflows). **Real rehearsal ran on the live database, smaller than planned**: 1 base video (20.9 s, real Kokoro voice, real MuseTalk presenter filmed on Modal CPU, all ten gates passed) and **1** real variant (planned 3: one hook clip was never filmed because the Modal credit for the billing cycle ran out, and two of the hooks turned out to be the same sentence), so 2 finished videos; post batch pending for the owner. The full chain including the simulated 48 h test, winner and budget proposal ran in the dev rehearsal. Not a "whole simulated week": see "M8 notes" | Pending (lead) |

## quality-v2: owner's voice and presenter as defaults (branch `quality-v2`, 2026-12-12)

The owner picked voice A (Gemini TTS `Sulafat`, the A/B style note) and accepted the moving presenter; the lead chose the `full` renderer.
`voice-natural` and `presenter-motion` were merged (conflicts only in README and this file; both features kept).

**What changed.** Defaults: `HOOKYARD_VOICE=gemini_tts` (make-video, engine-run), voice Sulafat for every presenter (`cast_voice`), `HOOKYARD_MOTION_RENDERER=full`, make-video `presenter=auto` (= `local_motion`, `local_musetalk` stays selectable; the `auto` plug-in falls back to it when the package or weights are missing). Gemini: ONE request per video (`read_bundle`: script and alternative hook lines, cut afterwards at the silences nearest to the whisper.cpp alignment, every part re-timed on its own); a per-day ledger on `ci-status` (`status/gemini-ledger.json`, Pacific-time day, cap 8, `ci/gemini_ledger.py`); speech cache kept by `actions/cache`; automatic fallback to `kokoro_directed` `af_heart` for the whole video, recorded in the job result (`voice.fallback`) and in `status/make-video.json`. make-video prepare now builds whisper.cpp and refuses Gemini audio whose timings are not whisper.cpp (the A/B spread words evenly). New trigger keys: `voice`, `renderer`, `gemini_daily`, `gemini_seed`, `max_minutes`, `samples`, `mode=voice`. `engine-run` passes `GEMINI_API_KEY`, the ledger and the cache and defaults to `gemini_tts`; `engine-tick` runs no voice or Gemini step (publishing and testing only), so nothing to change there. make-video triggers on `main`, `dev`, `quality-v2`, `real-video-cpu`, `presenter-motion`.

**Bugs found by the real runs.** (1) First cut of the take trusted the alignment and failed ("parts overlap"): after one real request the video fell back to Kokoro; fixed by using the alignment only as a guide to the nearest real silence and re-timing each part. (2) The fallback read in `af_bella` instead of `af_heart` (the constant was not on the class); fixed. (3) A failed variant lost its reason in the rolled-back job; the message now names it.

**Test video** (`quality-v2/` on `samples`; status `status/quality-v2.json` and `status/make-video.json` on `ci-status`): sample brand `sample-spec-test`, real script from the script department (Gemini text worked; 8 calls), Gemini Sulafat (`gemini-3.8-flash-tts`, 1 request, HTTP 200; the later runs 0 from cache), whisper.cpp word timings, `full` motion renderer, two film jobs. Base video 23.9 s, **all 12 gates pass** (loudness -16.4 LUFS, caption coverage 0.97, word error 0.045). Hook variants: A made, gates and join pass; **B failed the join "video" check (black or frozen frame detector at the hook-to-body cut) three times; cause not investigated**, so the set is base plus one variant. Lip-sync proxy r 0.12 against a null of 0.04 (reported as "pass: false" by the weak proxy; not SyncNet). Runner minutes: 75 billed for the video (prepare 2, film 39 + 30, finish 4), about 6 for the re-edit, about 100 in total for the day's work including CI and two voice-only runs. Gemini speech requests today: 3 (2 A/B, 1 here).

**What the frames show** (contact sheets read by eye, 12 frames across and 6 consecutive face crops): the face is clearly sharper than MuseTalk's mouth patch at phone size but soft in the 6-frame crop (skin texture smooth, eyes fine); the head moves and the expression changes; teeth are barely visible and blurry when the mouth opens wide; in several frames a faint vertical tone step runs down the left cheek and forehead (the pasted face crop against the portrait; present in the base and the variant); no jump between filmed chunks was visible at the sampled frames; captions sit at about two thirds down, clear of the face, with the AI label and spec-test label top left and the disclaimer lower; the cutaway card is shown with its own large text and the caption below it. Not checked: motion between sampled frames, audio of any kind.

## Voice, expressive route (branch `voice-expressive`, 2026-12-11)

The owner called the first real video's voice (Kokoro `bf_emma`, one take) monotone. Fix at $0, CPU only, no secrets.

**What was built**
- `engine/hookyard_engine/direction.py`, the **read director** (pure Python, 18 unit tests in `tests/test_direction.py`): sentences as
  synthesis units; 170 ms gaps inside a beat, 560 ms between beats (640 after the hook, 680 before the call to action);
  spoken forms (contractions, numbers, hyphen runs, "lumavale.example" -> "Loo-ma-vale dot example", the brand kit's `pronunciations`); per-beat energy
  and pace (hook 0.85 and 1.06x, call to action 0.5 and 0.92x); the hook's key word picked by a content-word heuristic or named by the caller.
- `plugins/voice/_directed.py`: per-sentence synthesis with a deterministic seed per sentence (and a re-draw when a sentence comes out
  implausibly short or long), edge trimming, gentle RMS levelling, 10 ms fades, pause assembly with equal-power crossfade for tiny
  gaps, pauses fitted to the 23 to 29 s read window without re-synthesis, and word timings from the existing whisper.cpp alignment
  (`media/whisper.py` + `media/align.py`; sentence spans when whisper.cpp is absent). No pitch shifting. A model that cannot be
  sped up (Qwen3-TTS) may be time-stretched by at most 10 % when the read still overruns.
- Plug-ins beside `kokoro`: `kokoro_directed` (livelier voices first, `af_bella` default), `chatterbox`, `chatterbox_turbo`, `qwen3tts`,
  and `stub_directed` for tests. `HOOKYARD_VOICE=...` chooses; the default is unchanged (`kokoro` stays as it was, byte for byte).
  `HOOKYARD_VOICE_STYLE=neutral|expressive`, `HOOKYARD_VOICE_SEED`.
- `voice.synthesize` uses the director for any `directed` plug-in (also for the alternative hook reads) and forwards `voice_pauses`; the
  edit stage then keeps the beat pauses (silences up to 0.85 s are no longer squeezed to 0.2 s on the first attempt; the single retry
  falls back to today's settings).
- `ci/voice_ab.py` + `.github/workflows/voice-ab.yml` (trigger: `ci/triggers/voice-ab` on this branch): the A/B set and its measures
  (`ci/voice_metrics.py`: Praat pitch via parselmouth, frame energy, pauses, whisper.cpp word error rate). Brand kits carry `"pronunciations"` (the sample kit `brands/sample-spec-test.json`: `{"Lumavale": "Loo-ma-vale"}`).
- `ci.yml` installs numpy and runs `pytest -m "not slow"`; `tests/test_voice_slow.py` (real synthesis, one short line per plug-in) is
  marked `slow` and skipped unless `HOOKYARD_SLOW_TESTS=1`.

**Measures** (round-one script of 72 words (since retired and replaced by a neutral script for the sample brand, so its words are not quoted here); on the MP3s that were published, all levelled to -16 LUFS; runner: AMD EPYC 9V74, 2 cores,
`status/voice-ab.json` on `ci-status`, run 48821036520). "Pitch spread" is the standard deviation of Praat F0 in semitones around the file's median,
"range" its 5th to 95th percentile. Word error rate is whisper.cpp base against the script: strict, then adjusted (brand name and address spellings,
UK/US spelling, "any time"/"anytime" counted equal). Synthesis seconds are wall time on the runner including model loading and word timing.

| File | Secs | Words/min (overall / speaking) | Median F0 Hz | Pitch spread (st) | Range 5-95% (st) | Loudness spread dB (sd / p10-p90) | Pauses of 0.15 s or more | Word error (strict / adjusted) | Synthesis s |
|---|---|---|---|---|---|---|---|---|---|
| 1-original-kokoro | 25.0 | 173 / 204 | 181 | 2.24 | 7.0 | 7.7 / 18.9 | 8 (7 over 0.4 s; mean 0.43, max 0.54) | 0.013 / 0.000 | 42 |
| 2-kokoro-directed | 27.8 | 156 / 188 | 195 | 3.93 | 8.8 | 8.5 / 21.7 | 12 (4 over 0.4 s; mean 0.40, max 0.74) | 0.026 / 0.000 | 41 |
| 3-chatterbox-neutral | 25.4 | 170 / 199 | 127 | 5.41 | 16.8 | 8.1 / 20.6 | 8 (4 over 0.4 s; mean 0.45, max 0.74) | 0.026 / 0.000 | 501 |
| 4-chatterbox-expressive | 23.9 | 181 / 213 | 151 | 5.39 | 16.5 | 8.0 / 20.2 | 8 (4 over 0.4 s; mean 0.45, max 0.74) | 0.053 / 0.000 | 462 |
| 5-qwen3tts-neutral | 29.6 | 146 / 154 | 255 | 4.26 | 14.4 | 7.8 / 19.7 | 5 (1 over 0.4 s; mean 0.33, max 0.42) | 0.053 / 0.000 | 358 |
| 6-qwen3tts-expressive | 29.0 | 149 / 158 | 252 | 4.06 | 13.7 | 7.8 / 19.6 | 4 (2 over 0.4 s; mean 0.40, max 0.44) | 0.066 / 0.039 | 402 |
| 7-chatterbox-turbo-neutral | 27.2 | 159 / 183 | 224 | 3.06 | 9.1 | 8.5 / 22.0 | 8 (4 over 0.4 s; mean 0.45, max 0.75) | 0.066 / 0.039 | 217 |
| 8-chatterbox-turbo-expressive | 26.8 | 161 / 186 | 220 | 2.75 | 8.5 | 8.4 / 21.4 | 8 (4 over 0.4 s; mean 0.45, max 0.74) | 0.026 / 0.013 | 182 |

**Reading the table, honestly.** F0 variation is only a rough proxy for "not monotone": it can flag a flat voice, not decide which voice is
better to hear. By that proxy: directing Kokoro raised the pitch spread from 2.24 to 3.93 st (+75 %) with the same model and a livelier
voice (the effect of the voice and of the director are not separated here); Chatterbox 500M reaches 5.4 st but its voice is a man's; Turbo's
woman's voice sits at 2.8 to 3.1 st, between the two Kokoro reads; Qwen3-TTS (woman's voice, median 253 Hz, very high) at 4.1 to 4.3 st but
slow (146 to 149 words a minute) and its pauses had to be squeezed to 60 % to fit the gate. Word errors are small everywhere; real
differences are one or two words in a few files (a dropped or swapped word); the brand name was written the same way in every file, including file 1 with no pronunciation help. The exaggeration knob of Chatterbox did not widen the pitch spread (5.41 vs 5.39
st); it raised the median pitch (127 to 151 Hz), sped the read up (25.4 to 23.9 s) and made the expressive read say "anytime" as two words: so "expressive" is a
different delivery, not a measurably wider one. Nobody listened to these files while writing this; the judgement is the owner's.

**Runner cost.** Files 3 and 4 (Chatterbox 500M, 25 s of speech each) took 501 s and 462 s, Turbo 217 s and 182 s (27 s), Qwen3-TTS 358 s and 403 s
(29 s), Kokoro 41 s each: all within the 20-minute allowance for one read. Runner-minutes used by this task (ceil per job, from the run list, CI
included): 102 before this section was committed. Two things went wrong on the way and cost minutes: the first full run died on a 14 GB disk
while installing Qwen into a third virtualenv (22 min lost, with the Chatterbox reads), and the publish step stopped at the samples branch's 40 MB
limit (the branch holds 39.1 MB of other media): file 8 (`8-chatterbox-turbo-expressive.mp3`, the weakest read) was therefore held back, with its numbers
published. The workflow is now three jobs (Kokoro, Chatterbox and Turbo / Qwen3-TTS / finish) with artifacts and merged results.

**Still open**
- Nobody has listened. File names, README and numbers are in `real/voice-ab/` (`samples`) and `status/voice-ab.json` (`ci-status`).
- Chatterbox (500M)'s only stock voice is a man's; the woman presenter h01 needs `chatterbox_turbo`, `kokoro_directed` or `qwen3tts`.
  Cloning is out of scope, so no woman's voice for the 500M model.
- Hook emphasis is only a stress mark on Kokoro (a small effect) and is not possible on the other models; word-level emphasis would need a model with markup.
- The weights caches (about 9 GB in total) exceed what is left of the repository's 10 GB cache limit next to the MuseTalk weights.
- The `kokoro_directed`, `chatterbox*` and `qwen3tts` plug-ins have not run inside `make-video` (only through `ci/voice_ab.py`); the
  voice department's directed path is covered by `tests/test_direction.py` with the tone-generating `stub_directed`.

## Voice, round two (branch `voice-natural`, from `voice-expressive` at 8a9bdbf, 2026-12-11)

The owner listened to round one: "It has a silly accent. It sounds robotic." Goal: the best voice possible for free (a few cents a video at most).
Nobody on the team can hear audio, so nothing below says how a clip sounds; the numbers are proxies and the owner's ear decides.

**Infrastructure.** Round two was first prepared while GitHub Actions was unavailable (a billing refusal on the earlier private repository); arms C, D, E were then synthesised on a build workspace (2 CPU cores) and Gemini arms A and B did not exist. Since the project moved to a public repository (free Actions minutes) the A/B runs on the public runners: see "Round three" below for what ran there. The round-two table below was measured on that workspace with the old round-two script; the files were never published.

**Built**
- `plugins/voice/gemini_tts.py` (`HOOKYARD_VOICE=gemini_tts`): ONE request for the whole script (the director's spoken text, beats as paragraphs, style note
  "warm, upbeat American woman in her late twenties talking to camera, conversational, about 165 words a minute, not an announcer"), disk cache by
  (voice, style, text), every attempt logged and counted, caps (3 per read, 8 per day), 429 with a long retry delay goes to the next model at once, 503 and short 429 are
  retried twice with backoff, model order `gemini-3.8-flash-tts`, `gemini-3.1-flash-tts-preview`, `gemini-3.8-flash-lite-tts`, both request shapes in Google's docs (`interactions` for the 3.8
  models, `generateContent` with `responseModalities: ["AUDIO"]` for older ones; one switch on HTTP 400/404), fallback to local Kokoro (natural, af_heart) recorded in `meta["fallback"]`.
  After the model: silences over 0.6 s are cut back (taken from the middle of the silence, 8 ms fades), pauses fitted to the edit stage's read window, at most 8 % pitch-preserving tempo, word
  timings by whisper.cpp, edit-stage loudnorm as for every voice. **Untested against the real API**: the request and response shapes come from Google's docs (a stored copy dated 2026-11-02), unit tests stub the call (`tests/test_gemini_tts.py`, 10 tests).
- `plugins/voice/chatterbox_female.py` (`chatterbox_female`, styles `calm`, `lively`): Chatterbox 500M conditioned on about 9 s of **Kokoro af_heart** that we synthesise ourselves (no real person's voice).
- `kokoro_directed` style `natural`: `af_heart` (VOICES.md overall grade A, the top grade), even speed 0.92, no stress mark, sentences of a beat read as ONE text (`DirectedVoice.group_by_beat`) so Kokoro carries its own rhythm and only the beat pauses are ours.
- `ci/voice_ab2.py`, `ci/voice_ab2_params.py`, `ci/gemini_tts_probe.py`, `.github/workflows/voice-ab2.yml`, `ci/triggers/voice-ab2`.
- Measures: round one's plus **join discontinuity** (`voice_metrics.join_stats`: at every pause of 0.15 s or more, the jump in median pitch and in mean speech level between up to 0.5 s of speech before and after; unit-tested) and an optional **MOS proxy** (`mos_proxy`, UTMOS22 through `tarepan/SpeechMOS`; **not run**: it downloads and runs third-party code from GitHub, which the build workspace refused, and CI was down; its licence was not verified here).

**Measures (A-E; MP3s, same loudness -16 LUFS; synthesised on the build workspace, not a runner; `status/voice-ab2.json` on `ci-status`)**

| file | secs | words/min (overall / while speaking) | median pitch Hz | pitch spread st | pauses over 0.4 s | join jump: pitch st median (max) | join jump: level dB median (max) | word error (strict / adjusted) | synthesis s | cost |
|---|---|---|---|---|---|---|---|---|---|---|
| A-gemini-sulafat | not produced | | | | | | | | | $0 free tier; about $0.006 paid |
| B-gemini-aoede | not produced | | | | | | | | | same |
| C-chatterbox-female-calm | 29.0 | 149 / 177 | 203 | 3.99 | 7 | 6.8 (12.5) | 7.1 (12.6) | 0.026 / 0.0 | 279 | $0 |
| D-chatterbox-female-lively | 28.3 | 153 / 179 | 213 | 3.79 | 4 | 5.5 (9.3) | 6.8 (9.9) | 0.026 / 0.0 | 247 | $0 |
| E-kokoro-american | 29.0 | 149 / 177 | 197 | 3.49 | 8 | 3.3 (12.1) | 7.2 (9.3) | 0.026 / 0.0 | 197 | $0 |

For comparison, round one (`status/voice-ab.json`): original Kokoro bf_emma spread 2.24 st; Kokoro directed af_bella 3.93 st; Chatterbox 500M stock (a man) 5.4 st; Turbo 2.8 to 3.1 st.

**Reading it, honestly.** Chatterbox on the synthetic reference does give a woman's pitch (203 to 213 Hz, against 127 to 151 for its stock man) and keeps about 4 st of spread, so the reference route works
mechanically; whether it stays "the same woman" in every beat and loses the robotic quality is for ears. The join check says the two Chatterbox reads change pitch more across pauses than the Kokoro natural read (median 5.5 to 6.8 st against 3.3 st): a
sentence-to-sentence reset is normal speech, so this only ranks files against each other; it does not say which joins are audible. The level jumps are alike (about 7 dB median): that is mostly the natural fall at a sentence end against
the start of the next, not a stitched seam. The pace target (160 to 170 words a minute) is not reached: while speaking all three read at 177 to 179 words a minute at Kokoro speed 0.92 or Chatterbox's own pace, and with the beat pauses the overall rate is 149 to 153; slowing
further would push the read past the 29 s window. Word errors are one word ("anytime" heard as two) in every file. Join and level numbers are rough proxies for "robotic"; nobody has listened.

**Gemini facts (docs/MODELS.md has the sources and caveats)**: models `gemini-3.8-flash-tts`, `gemini-3.8-flash-lite-tts`, `gemini-3.1-flash-tts-preview`, `gemini-2.5-pro-preview-tts` (30 prebuilt voices, women among them: Sulafat warm, Aoede breezy, Achird friendly, Leda youthful, Zephyr bright, Kore firm). Free tier reported (user post on Google's forum) at 3 requests a minute and **10 requests a day** for 3.8 Flash TTS since 2026-11-03; not confirmed by Google's pages. Terms: free-tier content may be used by Google to improve products
and may be read by reviewers; Google claims no ownership of outputs; no SynthID or other watermark is mentioned anywhere we could read (unknown, not verified); the 3.1 and 2.5 models are preview. Paid: $0.50 per 1M input and $9.00 per 1M audio output tokens (third-party price table; Google's own pricing page could not be opened here); a 25 s clip is about 625 output tokens: **about $0.006 a clip (0.6 cent)**.

**Other models (about 20 minutes of search, nothing adopted).** No new CPU model with a commercial licence turned up that is clearly better than Kokoro, Chatterbox and Qwen3-TTS: a 2026 guide lists Kokoro, Chatterbox, CosyVoice 2 (Apache-2.0), Dia, Sesame CSM, and Orpheus (Llama licence, attribution). CosyVoice 2 is the one not tried (Apache-2.0, a reference-prompt model, probably slower than Chatterbox on CPU); KittenTTS and Pocket TTS are smaller and flatter.

**Not done / unsure**
- Gemini arms A and B, the real Gemini request counts, the real daily limit, the real audio token count, SynthID: all need a run with the key (see round three).

- The MOS proxy was not run.
- The Chatterbox reference is a Kokoro clip: the result may carry some of Kokoro's character.

## Voice, round three (public repository, branch `voice-natural`, 2026-12-11)

The project moved to a public repository (free Actions minutes, 4-vCPU runners). The A/B script is now a neutral 72-word, 9-sentence script for the fictional sample brand (`ci/voice_ab.py`; pronunciations from `brands/sample-spec-test.json`). Round-one and round-two tables above were measured on the earlier, retired script; compare them with the table below only as rough proxies.

**Gemini TTS: not run.** The probe workflow (`ci/triggers/voice-ab2`, `probe=yes`, result `status/voice-ab2-probe.json` on `ci-status`) was run 8 times between 21:55 and 23:00 UTC; every time it reported `key_present: false`, i.e. the `GEMINI_API_KEY` Actions secret did not exist. So no model list, no voice test, no quota or error behaviour was observed: **0 Gemini requests were sent, arms A and B do not exist**, and everything the docs say about Gemini TTS limits, terms and price is still from Google's pages and forum reports, not from this repository's key. To finish: add the secret, then push `ci/triggers/voice-ab2` with `probe=yes`, then `gemini=A,B`, `max_requests=3`, `finish=yes`, `publish=yes`, `raw_run=48884055480` (the raw Chatterbox/Kokoro reads, kept 3 days) or `cb=yes`.

**Measures, arms C, D, E** (run 48884055480 synthesis, finish run on the MP3s; `status/voice-ab3.json`; files `voice-ab3/` on `samples`; GitHub runner, AMD EPYC, 4 cores; all levelled to -16 LUFS, 128 kbps mono MP3, no spoken labels):

| file | secs | words/min (overall / speaking) | median pitch Hz | pitch spread st | pauses over 0.4 s | join jump pitch st median | join jump level dB median | word error (strict / adjusted) | synthesis s |
|---|---|---|---|---|---|---|---|---|---|
| C-chatterbox-female-calm | 26.1 | 166 / 200 | 202 | 4.45 | 6 | 4.91 | 4.5 | 0.027 / 0.0 | 256 |
| D-chatterbox-female-lively | 25.4 | 170 / 208 | 211 | 3.88 | 5 | 3.05 | 3.3 | 0.027 / 0.014 | 199 |
| E-kokoro-american | 28.6 | 151 / 186 | 198 | 3.34 | 8 | 3.42 | 6.1 | 0.027 / 0.0 | 31 |

Nobody on the team can hear audio; these are proxies and make no claim about how any file sounds. Runner time: the Chatterbox/Kokoro job took 11 minutes, the finish job about 1 minute, probes about 1 minute each, plus CI.

## Presenter with head motion (branch `presenter-motion`, 2026-12-11)

The owner's verdict on the first test video: "a photo with the mouth barely moving". MuseTalk only redraws the mouth of a
still portrait. New free route `local_motion` (`gpu/motion_local.py`, `plugins/avatar/local_motion.py`): Ampixa
talkinghead (Apache-2.0; distilled Ditto + LivePortrait, MediaPipe crop, no InsightFace) animates the whole head from the
voice on a CPU. Licence review of every candidate: `docs/MODELS.md` "Head-motion presenter (CPU)".

**What was built**
- `local_motion` plug-in; `auto` now prefers it for the free route and falls back to `local_musetalk` when its package or
  weights are missing (`HOOKYARD_AVATAR_FREE=musetalk|motion` forces one). Creators hands the whole voice track and the
  chunk boundaries to the plug-in (`set_timeline`), so every body chunk is a piece of ONE motion timeline computed from the
  whole voice with a fixed seed: parallel film jobs join without a jump in pose, expression or blink state (bake-off seam:
  frame change at the cut 1.8x the clip's median frame change, inside a word ending, no visible jump in the frames).
- `make-video.yml`: `presenter=motion|musetalk` (default motion; the film jobs install talkinghead and download its
  ~170 MB of weights from Hugging Face at a pinned revision in the job, no Actions cache), and `mode=remake` +
  `remake=<ci/remakes/name>`: re-films an approved script with the same voice WITHOUT the database or the LLM (script
  re-checked by the deterministic claims gate, voice re-read by Kokoro and its length checked when the original is known,
  the real edit stage and all gates), result added next to the earlier files on `samples` (merge, nothing deleted).
- `presenter-ab.yml` + `ci/presenter_ab.py`: bake-off of the engines on the same portrait and voice; `ci/presenter_metrics.py`:
  proxy measures (head pose sd from MediaPipe Face Landmarker, blinks, mouth opening and its correlation with loudness,
  landmark-shape drift, flicker, mouth sharpness, compute per footage second). `ci/push_samples.sh` can remove old folders
  (`SAMPLES_REMOVE`). Brand kit folder configurable (`HOOKYARD_BRANDS_DIR`), remake folder too (`HOOKYARD_REMAKES_DIR`).

**Bake-off** (run 48883938945, public runner: 4 vCPU AMD EPYC 9V45; portrait h01; 8.24 s of Kokoro `bf_emma`;
`status/presenter-ab.json` on `ci-status`, clips in `real/presenter-ab/` on `samples`). All numbers are proxies.

| | MuseTalk on still (current) | talkinghead realtime (chosen) | talkinghead full |
|---|---|---|---|
| head yaw / pitch / roll sd (deg) | 0.09 / 0.19 / 0.35 | 1.56 / 1.73 / 1.13 | 1.46 / 1.56 / 1.18 |
| blinks in 8.2 s | 0 | 0 (4 in a 23 s video) | 1 |
| mouth opening range (gap / eye distance) | 0.067 | 0.165 | 0.175 |
| mouth vs loudness r (chance) | 0.18 (0.07) | 0.35 (0.06) | 0.32 (0.07) |
| landmark-shape drift p95 (% eye distance) | 0.7 | 2.4 | 2.3 |
| face second-difference (shimmer) | 1.2 | 4.0 | 4.3 |
| mouth sharpness vs the photo | 0.34 | 0.41 | 0.71 |
| compute s per footage s (4 vCPU) | 35.6 | 54.3 | 99.4 |

Drift and shimmer rise mostly because the head moves at all (they are near 0 for a still). Looked at frame by frame:
no melting background (shoulders and wall are the untouched photo), no cropped head, eyes stay aligned; the realtime
renderer is visibly softer around teeth and hairline than the full one (sharpness 0.41 vs 0.71 of the photo), teeth are
a soft white band rather than separate teeth, and a faint vertical light/shadow line on the forehead from the portrait
itself shifts a little with head turns. MuseTalk's mouth is soft and small, the head never moves; only the frame sways.

**Choice: realtime renderer** (about half the compute of full; full stays one setting away,
`HOOKYARD_MOTION_RENDERER=full`, if the owner prefers the sharper mouth at about 1.8x the minutes).

**Sample video, database-free remake through make-video** (run 48883938949; fictional sample brand; `real/sample-spec-test/
video-sample-motion.mp4` on `samples`): 21.0 s finished, 1080x1920, every gate passed on the first attempt (WER 2.7%),
spec-test label and disclaimer drawn; 23.8 s of footage in 2 film jobs, **43.7 compute-s per footage-s on 4 vCPU**,
**26 runner-minutes for the video** (prepare 2 + film 10 + 11 + finish 3; base video only, no hook variants).
On the 2-core build workspace the same renderer measured **66 compute-s per footage-s** (5 chunks of a 25.7 s voice,
58 to 77 s/s per chunk; the workspace was shared with another job part of the time).

**Capacity.** The public repository has no minute limit on standard runners. If the repository were private again
(1,000 of the 2,000 free minutes a month for videos, 2-vCPU runners at about 1.5x the 4-vCPU minutes, about 40
runner-minutes per base video): about 230 minutes a week, so **about 5 to 6 base videos a week**; on public 4-vCPU runners
the same 1,000 minutes would give about 8 to 9 a week (26 minutes each; about 6 to 7 with two hook variants).
`engine_weekly_capacity` was not updated (the remake path writes no database rows).

**GitHub Actions minutes used (this task):** about 70 on the new public repo (bake-off 37, sample video 26, CI ~6). The
first bake-off and CI runs on the old private repo were refused by billing (0 minutes).

**Not done / weak.** Hook-variant clips were not filmed with the new route in a real run (the code path is the same as
body chunks without a timeline). The Modal app (`gpu/app_musetalk.py`) is unchanged. No face restorer (the commercially
usable ones were not found). Mouth interiors (teeth, tongue) are soft at 1080x1920; the face crop is rendered at 512 px
and the portrait is 704x1248, so the whole picture is upscaled. Blinks start only after 2.4 to 4 s.

## Free CPU presenter route and the first real video (branch `real-video-cpu`, 2026-12-11)

No Modal anywhere: the Modal account is out of free credit for the cycle and has no card. Presenter footage is filmed on
GitHub Actions CPU runners instead.

**What was built**
- `gpu/musetalk_local.py`: MuseTalk 1.5 in-process on CPU (same pinned commit and weights as the Modal app, MediaPipe face
  boxes instead of DWPose/S3FD). Cheaper per frame than the Modal CPU path: the still portrait's face box, blend mask and
  reference latents are computed once per clip; only UNet + decoder run per frame; the idle sway is applied afterwards.
  The 3.2 GB UNet is built on the meta device and its weights memory-mapped (upstream loading needed 6.5 GB, more than a
  7 GB runner has). Decoder `HOOKYARD_MUSETALK_DECODER=taesd` (default, TAESD, MIT) or `full` (sd-vae-ft-mse).
- `plugins/avatar/local_musetalk.py` (free route, runner minutes in `usage()`, proxy lip-sync score) and
  `plugins/avatar/auto.py` (`HOOKYARD_AVATAR=auto`: Modal when configured and within this month's Modal budget, else the
  CPU route; Creators asks it before casting and before filming, so a presenter job no longer parks in
  `waiting_for_gpu_budget`). CPU-route usage is booked on `cost_ledger` with amount 0 and `runner_minutes=<n>` in the note.
- `plugins/storage/repo_samples.py`: files in a local folder (carried between the jobs of a run as the `state` artifact);
  finished videos and variants are also copied to `real/<slug>/` for the `samples` branch; rows get
  `meta.media_key = samples:real/<slug>/<file>` and no `media_url` (the Map shows "preview unavailable"). Refuses a finished
  file over 8 MB.
- Spec-test brands: `brands/sample-spec-test.json` (a fictional sample kit; real third-party kits stay private and are read from `HOOKYARD_BRANDS_DIR`), loader
  `python -m hookyard_engine.brands load brands/<slug>.json` (idempotent by slug, non-demo, existing jsonb fields only, no
  migration). Spec-test profiles: `settings(profile_id, 'spec_test') = true`, `videos.meta.spec_test` / `variants.meta.spec_test`;
  `SpecTestRefused` from `guard.require_not_spec_test`, checked first in `require_approval` (every publish, ad-test and
  budget path), in `scheduler.schedule_video` and in `publishing.queue`, in every mode (tests: sandbox off in the runner
  and the database, owner approvals given after that: refused, zero requests sent). The chain stops after the variants.
  Every spec-test video carries a second permanent label "SPEC TEST · not affiliated with the brand" under the AI label and
  the kit's required disclaimer at the bottom of the safe area, for the whole video and in every variant, with a gate
  (`notices`: drawn, inside the safe area, clear of captions and label).
- Tone rules as banned categories (`claims.TONE_PATTERNS`: shaming, outcome promise, price, social proof, comparison or
  superlative, medical or treatment, minors), from the kit's tone rules, in the deterministic gate (also on shot notes),
  in the reviewer rubric (rule D) and in the writer's prompt; for a tone-ruled kit every count must also be stated by an
  allowed claim ("Upload five photos" is rejected). Angles the rules rule out (price, comparison, problem) are not
  written. The kit's call to action replaces the writer's. Tests: 38 bad and 18 clean lines (`tests/test_tone_rules.py`).
- Cutaways for a kit without media: typographic cards made in code (`media/cards.py`, Hookyard's neutral dark style, no
  brand identity), placed on the point beats, never repeated, captions stay in place.
- Voice: the kit's `pronunciations` ({"word": "spoken form"}) are applied and web addresses are spoken as "name dot com";
  the whisper caption hint is the kit's `caption_hint` if set (a long product title as a hint made it skip the opening),
  else the first word or two of the product name.
- `make-video.yml` + `ci/make_video.py` (prepare -> matrix of film jobs -> finish), `presenter-cpu.yml` (bench, portrait),
  `ci/make_portrait.py`, `assets/presenters/h01.{png,json}`.

**Measurements (runner: 2 vCPU AMD EPYC 9V74, 8 GB, no AVX-512 exposed)**, from `status/presenter-cpu.json` (bench, 3 s and
2 s clips of the old p01 still): TAESD decoder **89 compute-seconds per footage second** (3.1 s per frame; 77 s/s once the
per-clip set-up is paid), full decoder **308 s/s**. Frames from both look the same at viewing size, so TAESD is the default
(3.5x cheaper). The same code on the build workspace (Xeon with AVX-512) runs about 3x faster.

**Presenter portrait.** No clean usable still on `samples` (m3 clips are 720x1280 with a small, MuseTalk-altered face). The
Actions portrait job failed twice (runner disk full; then a bf16/fp32 mismatch in the norm layers, fixed in
`ci/make_portrait.py`); the portrait `h01` (synthetic adult woman, 704x1248, SDXL base 1.0, seed 2101, 12 steps) was made
on CPU in the build workspace instead, and the coordinator approved keeping it rather than spending ~50 more runner-minutes.
`assets/presenters/h01.json` says so.

**Scripts.** Five script-mode runs (about 3 runner-minutes each) were read before filming; the prompt was tightened after
each (no invented facts or numbers, no narrated screens, neutral situations for tone-ruled kits, hooks that do more than
recite a claim, natural sentences) and `gemini-3.7-flash` was used for the last two (`model=` in the trigger file).

**The video** (`status/make-video.json` on `ci-status`, run 48719085646; samples `real/<slug>/` on `samples`):
profile for a third-party brand spec test (id 3, non-demo, `spec_test`), script 48 (angle myth, 72 words), presenter `h01`, Kokoro voice
`bf_emma`. Base video 22.8 s, 1080x1920 at 30 fps, 5.1 MB, all 12 gates passed on the first attempt (caption coverage
98.7%, WER 1.3%, -16.4 LUFS, peak -2.2 dBFS, notices drawn and clear); 2 hook variants (23.7 s and 23.5 s), gates and join
checks pass. Lip sync (proxy, mouth opening vs loudness, not SyncNet): r = 0.39 against a chance level of 0.05, pass.
Rows: video and variants carry `media_key = samples:real/<slug>/...`, no `media_url`; 0 posts, 0 approvals,
0 ad tests, 0 publishing jobs. Filming (run 48708642950): 7 clips, 34.2 s of footage, 2 film jobs (20 and 18 billed
minutes), **54 compute-seconds per footage second** (TAESD; better than the 89 of the bench because the per-clip set-up is
paid once per job), estimate before filming 74 runner-minutes, real 43 for the video (prepare 3 + film 38 + finish 2).
The final file was re-edited twice from the same clips (`reuse_clips_run`, about 5 minutes each, nothing filmed again):
first because a count card stood over a line about something else, then because cards were matched on the
words of their whole claim; cards now match on their own words only, and none of the kit's four cards matched this
script's lines, so the final video has no cutaways. Weekly capacity written to `engine_weekly_capacity`: about 5 base
videos (15 finished) a week on 1,000 free minutes a month.

**Not done / unsure.** The Actions portrait job never finished (see above). The lip-sync score is the weak proxy (SyncNet
runs on Modal). The script is compliant but plain; the
small Gemini models write stilted lines, and five prompt rounds improved compliance more than craft. Variant hooks are
picked in id order, not by quality. `gpu/app_musetalk.py` (Modal) was left unchanged and does not use the cheaper
per-clip path yet. Kokoro must give the same audio when a batch is resumed in a new run (it did; clip lengths are checked).

**GitHub Actions minutes (this task, private repo, billed per job rounded up)**: about 145 in total (bench 19, failed portrait jobs 7, five script-mode runs 17, filming run 43, failed or re-run prepares and re-edits 25, CI 34 and small jobs); budget 600. Per video on this route: 43. Capacity on this route
is written to `engine_weekly_capacity` assuming 1,000 of the 2,000 free minutes a month go to videos (the schedules and CI
use the rest). **A public repository would have unlimited free minutes and 4-vCPU runners: that is the owner's decision; the
visibility was not changed.**

## Date handling: one UTC clock (branch `fix-engine-dates`, 2026-12-10)
Two acceptance tests broke when the UTC date rolled over while the machine was still on the previous local day.
- `engine/hookyard_engine/clock.py` is the one clock: `now()` is always timezone-aware UTC, plus `today()`, `day_key()`, `day_bounds()`, `parse()` (a timestamp without offset is UTC) and `freeze()` for tests. Engine code no longer calls `datetime.now()` directly.
- Mixed clocks that were fixed: the trend-scan "once a day" check compared `created_at::date` (database session zone) with a Python UTC date; it now compares `created_at` with aware UTC day bounds, and the scan stamps `created_at` from the same clock. Naive timestamps (`as_of` payloads, `off_since`, scheduler `now`) are read as UTC, never as process-local time. Rule for SQL: never bare `current_date`, `now()::date` or `col::date`; use `(col at time zone 'utc')::date` or aware bounds.
- Per-account daily post limits count days in the account's own zone (`platform_accounts.timezone`, default UTC); the publisher's per-day rate rule is a rolling 24 h window, so it has no calendar day.
- Tests: `frozen_clock` and `process_tz` fixtures (tests/conftest.py); `tests/test_clock_dates.py` freezes 23:59:30 and 00:00:30 UTC with the process and database zones at UTC-05:00 and UTC+13:00 for start_brief, trend scan, the monthly budget window and the daily post limit. No test hard-codes a date relative to the real today. The suite is green under default TZ, America/Bogota and Pacific/Auckland.
- `ci/seed_demo.py` is seed version 3 and writes the migration 008 shapes (separate `ad_test` approval, `budget_move` with `extra_usd_per_day`/`max_total_usd`/unit `per_day`, a `claims_review` approval); a re-run replaces the demo profile's rows in place.
- `ci/summarize_junit.py` now publishes `failed_tests` (names, max 20) and `failed_tests_more`.

## Acceptance fixes (branch `fix-engine-acceptance`, 2026-12-10)

The independent acceptance review (`ACCEPTANCE.md`) found these engine problems. Each fix has a regression test; the
reviewer's reproduction scripts are ported into `tests/test_acceptance_safety.py` (sandbox_carryover.py, dup_post.py)
and `tests/test_acceptance_claims.py` (claims_attack.py).

| # | Finding | What changed | Proof |
|---|---|---|---|
| 1 | An approval tapped in sandbox later authorised a real post, budget move and the bundled $200 ad test | Migration `008`: `approvals.given_in_sandbox`, stamped by a database trigger from the global setting `sandbox_state` whoever decides (Map or engine); `decided_at` is the database's clock and cannot be rewritten. `guard.require_live` refuses any live post, ad test or budget change whose approval was given in sandbox, before the switch was turned off, or while the database switch is on (a live action needs BOTH `HOOKYARD_SANDBOX=0` and the database switch off). Turning the switch off (`python -m hookyard_engine.sandbox_state off ...`) creates fresh pending approvals for post batches still waiting. One approval no longer covers everything: `post_batch` = organic posts only; `ad_test` = its own approval stating `daily_usd_each`, `total_daily_usd`, `hours`, `max_total_usd`; `budget_move` states `extra_usd_per_day`, `max_total_usd`, the pauses and `unit` | `test_sandbox_carryover_approval_given_in_sandbox_never_posts_live`, `test_approval_decided_before_sandbox_was_turned_off_is_refused`, `test_the_sandbox_stamp_and_decision_time_cannot_be_rewritten`, `test_sandbox_approved_ad_test_and_budget_move_are_refused_live`, `test_a_post_batch_approval_never_covers_an_ad_test`, `test_queue_approve_release_flow_records_only` |
| 2 | Meta ads and Modal were `paid=False`, so the cost cap never applied | `plugins/ads/meta` is paid: live, the test's maximum spend (sum of daily budgets x hours) and every budget increase (extra per day x remaining days, at least one) are checked against `HOOKYARD_COST_CAP_USD` for the calendar month and booked on `cost_ledger` before the first request; with cap 0 nothing runs (not even credentials are read). Modal has its own monthly budget (`HOOKYARD_MODAL_MONTHLY_USD`, default the $5 free credit, x3 meter factor, never above free credit + cash cap), checked before every Modal call (presenter batch, SyncNet score, Modal Kokoro) and in Creators before filming; when Modal itself says "spend limit reached" all Modal work is parked until next month | `test_cap_zero_blocks_every_paid_action_even_live_with_fresh_approvals`, `test_ad_spend_counts_its_maximum_against_the_cap_and_is_booked`, `test_modal_budget_uses_this_months_ledger_and_the_meter_factor`, `test_modal_presenter_checks_the_monthly_budget_before_any_remote_call`, `test_presenter_job_waits_for_gpu_budget_instead_of_failing` |
| 3 | The live send ran inside the job's transaction (duplicate post after a late failure); slow uploads re-claimed after 10 min | `publishing.post_one` is long-running (no job transaction) and `publish_post` refuses a live send inside any transaction. The claim (`publishing`, idempotency token, heartbeat) is committed first; the platform id and "a request that can create the post was sent" are committed the moment they exist; every request refreshes the heartbeat (visibility timeout 120 s). A `publishing` post with a stale heartbeat is reconciled, never resent: TikTok status by publish_id, Instagram container status (publish once only), YouTube `videos.list`; when the platform cannot be asked, the post goes to `needs_check` for the owner. A network drop after a creating request also goes to reconcile / `needs_check` | `test_dup_post_live_send_inside_a_transaction_is_refused_before_any_request`, `test_dup_post_failure_after_the_platform_accepted_never_sends_twice`, `test_unknown_outcome_without_a_platform_id_goes_to_needs_check`, `test_worker_runs_the_live_send_outside_the_job_transaction_and_heartbeats`, `test_tick_hands_stale_publishing_posts_to_reconcile_jobs` |
| 4 | The fixed claims rules missed 30 of 42 adversarial lines; safety rested on a free-tier LLM | `claims.py` rewritten: normalisation (NFKC, Cyrillic/Greek look-alikes, invisible characters, leetspeak, spaced and dotted letters) and every reading checked for first-person singular and plural testimony, anecdote markers, invented social proof (counts, ratings, "everyone is switching", "doctors recommend"), health/body/results words, comparisons and named competitors, superlatives and guarantees, product properties (`-proof`, `-safe`, `-free`, eco, origin), and EVERY quantity (number words included) against the allowed claims, with a hot/cold check. Pipeline fails closed: if the reviewer errors or gives no verdict, the line is not approved (`unreviewed`), is not rewritten, and waits on a `claims_review` approval the owner can approve; a run where the reviewer never answered approves 0 hooks, starts no scripts and logs why. Duplicate texts after rewrites are dropped at the source | Labelled set `tests/data/claims_set.json` (107 lines). **Deterministic gate alone, before -> after: reviewer's 42 adversarial lines 10 -> 42 caught; our 38 adversarial lines 6 -> 38; false rejections on the 27 clean lines 0 -> 0.** Our own lines were written while building the rules, so they flatter the new gate; the reviewer's 42 are the fair measure. Tests: `test_deterministic_gate_alone_catches_every_adversarial_line`, `test_presenter_voice_lines_are_not_rejected`, `test_a_run_where_the_reviewer_never_answered_has_zero_approved_hooks_and_waits_for_the_owner` |
| 5 | Nothing in the product started the engine; the trend scan wrote to a throwaway database | Job type `pipeline.start_brief` (payload `{profile_id}`, key `start_brief:<profile_id>:<YYYY-MM-DD>`; contract in README). `engine-run.yml` every 6 hours: a plan step, then due jobs within 25 min / 200 jobs / 30 Gemini calls; Modal only if the monthly budget and `HOOKYARD_MODAL_PAUSED_UNTIL` (default 2027-01-01) allow; presenter jobs otherwise wait in `waiting_for_gpu_budget`. `trends-daily` writes to the live database for every real profile with a brand kit (once per row per day). `engine-tick.yml` every 3 hours instead of 30 minutes | `test_start_brief_job_starts_the_pipeline_once_per_profile_per_day`, `test_engine_run_runs_due_jobs_and_parks_presenter_work_when_modal_is_not_allowed`, `test_daily_trend_scan_writes_real_profiles_once_a_day`, `test_schedules_protect_the_actions_minutes_and_engine_run_guards_modal` |
| 6 | The public media endpoint reloaded the Volume on every miss | `gpu/miss_cache.py`: misses answered from memory for 10 min, at most one reload per 30 s per container and 60 an hour. **Residual cost:** every request still starts or keeps alive a 0.25-CPU container for a few milliseconds (max 2 containers); a sustained flood keeps them warm, roughly $0.0001 per container-minute at list price, and links still never expire. Not redeployed (Modal credit exhausted): takes effect at the next `modal-deploy` | `test_random_token_flood_does_not_reload_the_volume_each_time` |
| 7 | Smaller items | Hooks deduplicated in the scripts stage; cutaway product pictures now sit in the upper frame (y 320 to 1290) and captions shown during a cutaway move to y 1420 (or are hidden), with an 11th gate `captions_clear_of_product` using rendered caption pixels; budget proposal summary names the pauses, per day and in total; `docs/MODELS.md` lists Gemini, whisper.cpp + ggml-base, the Piper lessac voice (dataset licence unverified, demo audio only), Kokoro, SDXL, MuseTalk, LatentSync; demo hook K rewritten ("This flask went into a day pack at seven.") and its audio regenerated with the same voice | `test_captions_move_below_a_cutaway_and_never_cover_a_product_picture`, `test_scripts_stage_never_approves_two_identical_hooks`, `test_budget_proposal_states_per_day_total_and_the_pauses`, `test_committed_demo_hooks_pass_the_claims_gate`, `test_models_doc_lists_every_model_in_use` |

Not done here: the cutaway push-in on stills was dropped (the product now sits in a fixed box); the render tests
(`m4-render.yml`) were not re-run, so the new cutaway geometry is proven by the geometry test and a local ffmpeg check,
not by a full render. The ci-status Modal ledger (`gpu/budget.py`, $3 build cap) is still used only by the M3/M8
workflows; `engine-run.yml` relies on the database ledger and the pause date instead.

### Estimated GitHub Actions minutes per month (all schedules)

GitHub bills each job rounded up to the minute. Free plan: 2,000 minutes a month for a private repository (public
repositories are not charged).

| Schedule | Runs a month | Minutes a run | Minutes a month |
|---|---|---|---|
| `engine-tick.yml` every 3 h (was every 30 min: 1,440 runs, about 1,440 min) | 240 | about 1 | about 240 |
| `engine-run.yml` every 6 h, nothing due (plan only) | up to 120 | about 1 | up to 120 |
| `engine-run.yml` runs with media work (tool install about 8 min + up to 25 min work, hard stop 45) | about 30 if the owner starts one batch a day | 15 to 35 | 450 to 1,050 |
| `pipeline-smoke.yml` `trends-daily` | 30 | about 1 | about 30 |
| Total from schedules | | | **about 400 idle; about 850 to 1,450 with a batch a day** |

Pushes add `ci.yml` (about 2 min each) and `map-ci.yml`. A batch every day plus heavy development can pass 2,000 on a
private repository: then start batches every other day or raise `engine-run.yml`'s interval.

## Parking lot

Things that need a human or a later decision. Nothing here blocks the build.

- Object-storage provider is undecided. Only the `Storage` interface and a local-folder stub exist.
- `DATABASE_URL`: the Neon database is connected to the Vercel project. For the `db-migrate` workflow the owner must also add `DATABASE_URL` as a GitHub Actions secret by hand (https://github.com/<owner>/hookyard/settings/secrets/actions); without it the workflow reports `skipped: no DATABASE_URL secret`. Queue and pipeline tests still run in CI against a Postgres service container.
- **Owner sets `HOOKYARD_OWNER_PASSCODE` in Vercel** (project `hookyard`, Settings, Environment Variables; a long random value, Production). Until it is set the live Map is read-only and shows only the demo brand; once set, the whole site (pages and API) asks for the passcode at `/login`, and New profile, settings and Approve write to the real database.
- The `verify-secrets` workflow runs on push to any branch when its files change, but its manual "Run workflow" button only appears once the file is on the default branch (`main`).
- Claims checker is deliberately strict (no first-person text). The real-review quote path is built in M2 (see "M2 notes"); the demo reviews in the smoke run are labelled fixtures, not real customers.
- **Owner decides whether to add a payment method to Modal for GPU and $30 monthly credit: https://modal.com/settings** (workspace `<modal-workspace>`, Billing / Plans). Without a card the account has $5 of free credit a month and refuses every GPU function ("Please add a payment method to use T4 GPU functions"; L4 the same), so presenter footage runs on CPU containers only, which is slow and dear (M8 measured capacity below). Adding a card raises the free credit to $30 a month and does not by itself charge anything; the build's own ledger still stops all Modal spend at $3 (`gpu/budget.py`). Then the GPU bake-off is exactly two pushes, both to branch `m3-voice-creators` (the M3 workflows only run from there, so a merge can never start one):
  1. `ci/triggers/modal-deploy.json` = `{"apps": ["musetalk", "latentsync", "echomimic"], "device": "t4", "nonce": 7}` (deploys the T4 apps; result in `status/modal-deploy.json`);
  2. `ci/triggers/m3-bakeoff.json` = `{"candidate": "musetalk", "device": "t4", "budget_gpu_s": 300, "clip_s": 5, "presenter": "p01", "repeat": 2, "nonce": 10}` (measures MuseTalk on a T4; result in `status/m3-bakeoff.json` and `status/m3-capacity.json`). Repeat push 2 with `"candidate": "latentsync"` and `"echomimic"` to compare.
- EchoMimic (third shortlisted engine) is GPU-only (a video diffusion model, far too slow on CPU); its image build failed once on `av` (fixed by moving to `av==12.3.0`, not yet rebuilt) and it has never run.
- Voice timings: Kokoro gives word start/end times for English directly, so whisper.cpp is not needed for voice-over captions. M4 can still use whisper.cpp to time captions against the final mix.
- Storage endpoint `https://<modal-workspace>--hookyard-files.us-east.modal.run/f/<token>.<ext>` (from `status/modal-deploy.json`): read-only, unguessable 32-character tokens, no login, no expiry, no listing. Anyone holding a link can fetch that file, and each fetch costs a few CPU-milliseconds of Modal credit. Good enough for the owner's dashboard previews; not a CDN.
- The `samples` branch is shared with other milestones (M3, M4 and M8 write there). `ci/push_samples.sh` (one script for every workflow) changes only its own folder, keeps all others and force-pushes a single commit with a lease, so media never piles up in history.
- **Music (owner, per brand):** the music matcher is off by default and plays only tracks a brand uploads and confirms it holds the rights to (`rights_confirmed`). Owner supplies royalty-free tracks or picks a licensed source (for example a music licence or a library with a clear commercial-use and social-platform grant); nothing is downloaded or bundled. Platform-licensed sounds inside TikTok, Reels and Shorts are chosen in the platform app at posting time, not by this engine.
- **Live trend sources need keys or approvals (owner, after the build).** Nothing breaks without them: each source is inactive until its secret exists, and the seed library fills the list. Add each value as a GitHub Actions secret at https://github.com/<owner>/hookyard/settings/secrets/actions (never paste a key into chat or a file).
  - `YOUTUBE_API_KEY` (YouTube Data API v3, most-popular short videos by region; free; default quota 10,000 units a day, we use 1 per run). Steps: sign in at https://console.cloud.google.com/ and create or pick a project, enable the API at https://console.cloud.google.com/apis/library/youtube.googleapis.com, then create an API key at https://console.cloud.google.com/apis/credentials (restrict it to "YouTube Data API v3"). No audit needed for read-only public data.
  - `META_AD_LIBRARY_TOKEN` (Meta Ad Library API, active ads for a search term). Steps: (1) confirm identity and location at https://www.facebook.com/ID (Meta says it can take a few days); (2) create a developer account and an app at https://developers.facebook.com/apps/ ; (3) generate a user access token from that app (Graph API Explorer: https://developers.facebook.com/tools/explorer/ ) and store it as the secret. Limits that matter: for commercial ads the API only returns ads that reached the EU (and political/issue ads anywhere), so set `HOOKYARD_META_AD_COUNTRIES` (default `DE`); user tokens are short-lived unless exchanged for a long-lived one, so expect to refresh it. API reference: https://developers.facebook.com/docs/graph-api/reference/ads_archive/ . Product page: https://www.facebook.com/ads/library/api
  - TikTok trend data has **no permitted route for this product today**: the only official API (Research API, application at https://developers.tiktok.com/products/research-api ) is for independent academic or non-profit researchers, not commercial use, and TikTok Creative Center has no public API (its pages are for people to read; scraping them is against the terms). Not built. Revisit if TikTok opens a commercial trends API.
  - Instagram Reels trend data: no official trends API exists (Meta Content Library is for approved researchers). Not built.
- **Publishing and ads setup (owner, Window 2; full steps in `docs/PLATFORMS.md`).** Nothing in M6 needs these to build; every adapter is inactive until its account is connected on the Connect page. Never paste a token into chat or the repo.
  - TikTok developer app, Login Kit plus Content Posting API, scope `video.publish`: https://developers.tiktok.com/apps/ . Audit (public posting stays blocked until it clears): https://developers.tiktok.com/doc/content-posting-api-get-started and https://developers.tiktok.com/doc/content-sharing-guidelines . Keep the posting account private until then.
  - Instagram: switch the account to Business or Creator in the Instagram app, link it to a Facebook Page (https://www.facebook.com/pages/create), create a Meta app with Facebook Login for Business at https://developers.facebook.com/apps/ , permissions `instagram_basic`, `instagram_content_publish`, `pages_read_engagement`; App Review for Advanced access: https://developers.facebook.com/docs/app-review/ . Business verification if asked: https://business.facebook.com/settings/security
  - YouTube: Google Cloud project https://console.cloud.google.com/projectcreate , enable https://console.cloud.google.com/apis/library/youtube.googleapis.com , OAuth consent screen and client at https://console.cloud.google.com/apis/credentials/consent and https://console.cloud.google.com/apis/credentials (scope `youtube.upload`; publish the consent screen to production), then the API compliance audit form to lift the private lock: https://support.google.com/youtube/contact/yt_api_form (verify the URL).
  - Ad account for Meta ads: https://business.facebook.com/ and https://adsmanager.facebook.com/ (payment method, identity at https://www.facebook.com/ID if asked), Marketing API product on the same developer app, system user and long-lived token at https://business.facebook.com/settings/system-users . TikTok Ads later: https://ads.tiktok.com/marketing_api/homepage
  - **Decide the testing budget**: the default test is 20 variants x $5 a day x 48 h = about $200 per base video (assumes CPM near $9); the reel's 62 base videos a week would be about $12,000 a week. Choose how many variants per test, which base videos get tested, and the daily amount (`HOOKYARD_TEST_DAILY_USD`, `HOOKYARD_TEST_HOURS`, `HOOKYARD_WINNER_BOOST_USD`). The Winner picker waits for 1,000 impressions per variant and 24 hours; a smaller budget makes it wait longer, not guess.
  - **Organic volume**: the default cap is 3 posts per account per day (`HOOKYARD_ORGANIC_DAILY_CAP`) and one variant per base video per account. 62 base videos a week need about 3 accounts per platform to post each video once a week at that cap.
  - Several fields were not confirmed from current docs because the doc hosts were refused from the build workspace; they are listed as "from memory, verify" in `docs/PLATFORMS.md` (for example YouTube `containsSyntheticMedia`, the Meta Marketing API field names, the TikTok audit steps). Check them against the first real private test post in each platform.
- **Owner creates the platform developer apps and sets `HOOKYARD_TOKEN_KEY` (M7, Connect page).** Until then `/connect` shows each platform as not connected and its Connect button is a placeholder that starts no sign-in. Steps (also on the page): TikTok developer app https://developers.tiktok.com/doc/getting-started-create-an-app with the Content Posting API https://developers.tiktok.com/doc/content-posting-api-get-started (audit per https://developers.tiktok.com/doc/content-sharing-guidelines); Meta developer app https://developers.facebook.com/apps/ for Instagram content publishing https://developers.facebook.com/docs/instagram-platform/content-publishing/ and the Marketing API https://developers.facebook.com/docs/marketing-api/get-started ; YouTube Data API v3 in Google Cloud https://console.cloud.google.com/apis/library/youtube.googleapis.com and the audit form https://support.google.com/youtube/contact/yt_api_form . Then set `HOOKYARD_TOKEN_KEY` in Vercel (project `hookyard`, Settings, Environment Variables): 32 random bytes in base64, for example the output of `openssl rand -base64 32`, typed by the owner, never pasted into chat. After that the OAuth routes can be built (a later milestone).
- Gemini free tier is shared and was overloaded when tested (see "Gemini notes"). If runs become unreliable, the owner can enable billing on the Google AI Studio project (https://aistudio.google.com/apikey) or add a second provider as a brain plug-in. Not needed for the build.

## M1b notes (the Map on Postgres)

- **Provider**: `apps/map/lib/data/postgres.ts` implements the whole `DataProvider` interface with the `postgres` client (pooled-URL friendly). Selected when `DATABASE_URL` is set and `HOOKYARD_DATA_PROVIDER` is not `demo`. Server-side only (server actions and server components); the connection string never reaches the browser or logs.
- **Badges**: DEMO DATA follows the active profile's `is_demo` flag; a separate SANDBOX badge follows `HOOKYARD_SANDBOX` (same switch as the engine).
- **States**: reachable but no profiles gives an empty state with "New profile"; unreachable or un-migrated gives a plain error panel with no connection details.
- **Writes**: New profile (profile + brand kit + allowed claims), white-label settings, Approve / Not yet (decision + agent_log line; post approvals queue the engine's `publishing.post_approved` job, budget approvals record a `budget_moves` row), picked presenters.
- **Access control**: `HOOKYARD_OWNER_PASSCODE` gate (signed http-only cookie, constant-time compare, throttled logins); without it a database-backed Map is read-only and shows only `is_demo` profiles. Details in `apps/map/README.md`.
- **Schema**: migration `003_map_budget_moves.sql` (additive): `budget_moves` table plus read-path indexes. Nothing else was needed; agents are derived from `agent_log` and approvals, trends numbers from `observed` or `data`.
- **Migrations and seed**: `ci/db_migrate.py` (tracked in `schema_migrations`) and `ci/seed_demo.py` (Fernlight demo brand: 62 base videos, 1,240 variants, 3,720 posts, ad tests, approvals; all `is_demo`), run by `.github/workflows/db-migrate.yml`; result in `status/db-migrate.json` on `ci-status`.
- **Tests**: provider tests run against a local Postgres when `HOOKYARD_TEST_DATABASE_URL` is set (each run uses a throwaway schema) and are skipped otherwise; `.github/workflows/map-ci.yml` runs lint, tests (with a Postgres service) and the build, and reports `ci/map-<branch>.json`.
- Known limits: the login throttle is per server instance; with several profiles every page load reads each profile's snapshot (fine at this size); `claims_review` approvals are supported by the Map but the engine does not create them yet; the live agent roster is 23 named workers, not the reel's 112.

## M4 and M5 notes: Edit and Variants (branch `m4-edit-variants`)

**What exists.** `departments/edit.py` (`edit_video`, handler `edit.compose`), `departments/variants.py` (`make_variants`, handler `variants.make`), helpers in `engine/hookyard_engine/media/`, the plug-in `plugins/render/ffmpeg.py` (`HOOKYARD_RENDER=ffmpeg`; the default stays `stub`, and with the stub both handlers keep their old fake-bytes path), migration `005_edit_variants.sql` (additive: `videos.ai_label/gates/gates_ok/meta`, `variants.letter/state/error/ai_label/gates/gates_ok/meta`, one variant per hook per video), demo inputs in `render/demo/`, `ci/m4_render.py` and `.github/workflows/m4-render.yml`. Tool setup and brand-kit settings are in `render/README.md`.

**How a video is made.**
1. Cutter: whisper.cpp hears the speech; the words are matched to the script text (captions show the script's spelling with whisper's times, so a misheard word never reaches the screen). Silences over 0.35 s shrink to 0.2 s, dead air at the ends shrinks, every cut sits on the frame grid. Cuts fall in the pause between beats; each beat gets a different punch-in (1.0, 1.10, 1.04, 1.14), so every beat boundary is a visible cut on one presenter shot. The presenter clip is covered and cropped to 1080x1920 at 30 fps; any 9:16-ish mp4 plus any wav or flac works.
2. Captions: phrase groups of up to 4 words (2 lines at most, 864 px wide at most), gold current word, centred at 61% of the height. The top 12% and bottom 20% stay clear. Libass draws them (ffmpeg `ass`). HyperFrames was not needed and is not used.
3. B-roll: brand-kit media (`extra.media`) on the "point" beats, matched to shot-note words: the first point gets a full-frame cutaway (whole image over a blurred copy, slow push-in), the next a picture-in-picture card. No media, no b-roll. The demo uses three synthetic images labelled DEMO.
4. Music: off by default. When on, only tracks with `rights_confirmed: true`; ducked under the voice with a side-chain compressor; soft fades where segments meet. Proven with a synthetic test tone (not music, not shipped) in the workflow; no real track was ever downloaded.
5. AI label: "AI-generated presenter" burned in for the whole video, top-left just under the top 12% (`top-center` and `top-right` also available; the default per platform is in `media/safe.py`). `safe.resolve_ai_label` ignores a request to turn it off while the avatar plug-in is an AI avatar (everything except `human` and `upload`). The flag is stored on the video row (`ai_label`, `meta.ai_label`) and on every variant row.
6. Audio: voice normalised to -16 LUFS (two-pass loudnorm, true peak -1.5 dB), AAC 128 kb/s. H.264 high profile, CRF 23, max 5 Mb/s (the demo came out at 0.8 Mb/s, 2.6 MB for 25 s).
7. Gates (`media/gates.py`, stored per video in `videos.gates`, with `gates_ok`): file ok (ffprobe plus a full decode with no errors), duration 20 to 32 s, 1080x1920 at a constant 30 fps (from packet timestamps), audio present, no clipping (peak at or below -1 dBFS and no clipped samples), loudness -19 to -13 LUFS, caption coverage at least 90% of spoken words, captions inside the safe area, AI label present and clear of captions, file size. A failing video is rejected and remade once with adjustments (`gates.retry_adjustments`: tighter silence trim, 3 dB more headroom, narrower captions, whisper without a hint); a second failure raises `MediaError` and the video row is `rejected`. Safe area is measured on real pixels (the captions are drawn on a black frame and the lit-pixel box is checked), not only from the layout estimate. Caption coverage is measured independently: whisper is run again on the finished audio and each spoken word must have a caption with the same or a near spelling within 0.7 s. This is fuzzy on purpose (whisper says "lunchime", the caption says "lunchtime"); the strict word error rate of whisper against the script is reported separately.

**How variants are made.** The base video is two segments: the hook (to the middle of the pause after the hook beat, about 3.07 s in the demo) and the body. A variant re-renders only a hook segment (the hook's presenter clip and speech, trimmed, loudness-normalised, captioned, labelled) and joins it to the stored body. The video of the body is stream-copied (never re-encoded); the check is a per-packet md5 of the body's video in the variant against the base file (identical in all 20). Audio cannot be stream-copied across a join without a gap or a duplicate packet (AAC frames are 1024 samples and never line up with video frames; the first attempt lost a frame at the join), so each segment keeps its audio as exact PCM and the joined audio is encoded to AAC once per file. That re-encodes the body's audio (cheap, about 0.2 s) but removes any seam; the decoded body audio of a variant differs from the base by -29 dB RMS at worst (codec noise only). This is the "re-encode a minimal window" fallback, done always for audio and never for video. Join checks per variant: audio peak within 10 ms of the cut at most 0.009 (the cut is in the pause), largest sample step within 5 ms at most 0.0004, no black frame and no frozen frame (ffmpeg `blackdetect`, `freezedetect`) in the 1 s around the cut, body video identical, duration. Variant bookkeeping is `media/variantlog.py`: a hook keeps its letter for life, only hooks without a "done" row are made, a failed one is retried alone with the same letter, the 21st hook is dropped. `DirStore` (files) and `DbStore` (rows in `variants`) both follow this; the workflow breaks hook G on purpose in the first pass and shows that the other 19 are made, then that the second pass makes only G and leaves the 19 finished files untouched (same mtime and hash). The handler also raises when any variant failed, so the queue retries only what is missing.

**Interface note for M3.** The Render slot passes bytes, which cannot carry shot notes, brand media or a presenter clip per hook, so the departments call `edit_video` / `make_variants` directly and the plug-in is the Media-shaped door (`compose`, `swap_hook_clip`; plain `swap_hook(base, text, label)` raises, because a hook is a presenter plus a voice). The stage reads files, so the real plug-ins only need to produce an mp4 (any size, covered and cropped) and a wav: for the base video from the storage URIs the Creators and Voice handlers already pass on (`footage_uri`, `voice_uri`), for each hook from `payload.hook_clips = {hook_id: {video_uri, audio_uri}}` or, when absent, from `voice.synthesize(hook_text)` (wav bytes) and `avatar.render(avatar_id, audio, hook_text)` (mp4 bytes). The hook clip should be about 3 s (1.2 to 4.6 s is accepted). Not yet tried against M3's real output.

**Evidence** (run 48597531598 in Actions, commit `0ded2c4`, 2 vCPU AMD EPYC, ffmpeg 8.0.1; `status/m4-render.json` on `ci-status`, samples in `m4/` on `samples`): 62 tests passed there (57 unit, 5 render including the real job handlers on Postgres), ci.yml 216 passed and 6 skipped (render tests skipped there). Base video: 24.93 s, 1080x1920 at 30 fps, 2.6 MB, first attempt passed all ten gates; whisper word error rate against the script 2.7% (with the product name as the only hint; hinting with the whole script made whisper repeat lines and score 36%, so the hint is the product name only), caption coverage 98.6%, loudness -16.2 LUFS, peak -1.2 dBFS. Variants: 20 of 20, all gates and join checks passed, durations 23.9 to 25.5 s, hook word error rate 8.4% on average (short 3 s clips; captions still show the script's words), resume test passed.

**Measurements (Actions, 2 vCPU).** Base video from presenter clip, voice and script to gated mp4: **30.7 s wall, 53.6 CPU-seconds** (whisper 5.1, hook segment 1.3, body segment 14.5, gates 8.0, the rest about 2; the gates include a second whisper pass and a full decode, and are most of the avoidable cost). One variant including its checks: **7.2 s wall, 11.7 CPU-seconds** (average of 20); render only (hook cut, render, join): 2.4 s wall, 3.5 CPU-seconds. Job setup was 103 s on a cold cache (apt ffmpeg, whisper.cpp build and model); with the tools restored from cache expect well under a minute.

**Free Actions month (2,000 minutes, private repo), at those speeds**, ignoring job setup and per-job minute rounding (batch many videos in one job): base videos only, about 3,900; variants only, about 16,700; the reel's mix of 1 base to 20 variants (173.9 s per set), about **690 base videos and 13,800 variants**. The reel's weekly volume (62 base, 1,240 variants) costs about 180 minutes, so a free month covers about 11 reel weeks of editing and variants. Edit and Variants are not the bottleneck; GPU presenter footage (M3) will be. A public repo has no minute limit. Skipping the second whisper pass and full decode in the gates for variants (or sampling them) would cut a variant to about 3 s.

**Honest limits and not done.**
- Inputs are placeholders: a cartoon presenter whose mouth follows the speech, and offline TTS (Piper "lessac" voice through sherpa-onnx) speech. The video proves the mechanics, not how a real avatar looks. The TTS leaves only short pauses, so silence trimming barely changes the demo; its logic is covered by unit tests, not by the demo run.
- Real M3 plug-ins not tried (above). Side rails of each app (like, share buttons on the right) are not modelled beyond a 10% side margin and a width cap; only the top 12% and bottom 20% are enforced as the brief says.
- Hook clips are cut by silence detection, not by lip position: a real clip that ends with an open mouth would join abruptly. The 1 s freeze check found that a clip with no trailing pause must not be padded with a held frame (fixed: at most 2 frames).
- Music has only been exercised with a synthetic tone; ducking was checked by level, not by ear. With music on, the music dips for about 0.25 s at the hook/body join.
- Duration retry only tightens silence trimming (no speed-up); a script far outside 20 to 32 s fails twice and is rejected.
- Caption coverage is a fuzzy independent check, and the safe-area test measures drawn pixels on a black frame, not on the real video (b-roll cannot add text there; DEMO images carry their own text).
- Actions had ffmpeg 8.0.1 (apt), the workspace 6.1; both gave the same results.

## M6 notes: Publishing and Testing, engine side (branch `m6-publish-testing`)

**What exists.** `engine/hookyard_engine/platforms/` (errors and state mapping, approval and disclosure guards, `credentials` interface with only `none`, HTTP Senders, retry, Postgres rate limiter, scheduler, winner statistics, simulator, the publisher base class), adapters `plugins/publish/{tiktok,instagram,youtube,router,stub}.py` and `plugins/ads/{meta,stub}.py`, departments `publishing.py` and `testing.py`, migration `006_publish_testing.sql` (additive: `platform_accounts`, `ad_accounts`, `platform_credentials` columns only, `rate_events`, new `posts` and `ad_tests` columns, `ad_stats`, `approvals.executed_at`), `ci/m6_sandbox.py` and `.github/workflows/m6-sandbox.yml`, `docs/PLATFORMS.md`. Select the real adapters with `HOOKYARD_PUBLISH=router` and `HOOKYARD_ADS=meta`; the defaults stay `stub`, which run the same code path with no credentials.

**Behaviour changes to M0 flow.** Organic posts are now one variant per account per base video (the old "every variant to every platform" was the spam pattern), the 20 variants go to the ad adapter as test creatives, `ad_tests.platform` is `reels` with `ad_platform = meta`, and a post's state moves `awaiting_approval -> queued -> sandboxed/posted` through three jobs (`publishing.tick` finds due posts, `publishing.post_one` sends one post, so one live send is one transaction). With no connected account, sandbox makes one clearly-named not-connected placeholder account per platform so the queue can be shown. `tests/test_pipeline.py` was updated for this (3 posts and 20 ad tests instead of 60 and 60).

**Approvals.** `post_batch` approves the organic plan and the test spend (`payload.ad_test.max_total_usd`); `budget_move` carries `moves` (test, from, to, boost or pause). The Map approves rows; the engine never decides one. The Map's approve action only queues `publishing.post_approved`; for `budget_move` it records `budget_moves`, and the engine applies approved moves from `testing.evaluate` or the `testing.apply_budgets` job.

**Evidence.** Local: 307 tests pass (`tests/test_platforms_unit.py`, `tests/test_publish_db.py`, `tests/test_m6_sandbox_script.py` added). Sandbox run: see `status/m6-sandbox.json` on `ci-status` after `m6-sandbox` runs (6 base videos x 20 variants, 6 accounts, 36 posts recorded and none sent, 120 simulated ad tests, 18 of 18 true simulated winners found with 0 false winners at 48 h, 6 budget proposals, 36 recorded budget changes after approval and none on re-run, 0 network attempts).

**Not done / unsure.** No real request was made, so endpoint details marked "from memory, verify" in `docs/PLATFORMS.md` may be off. The token store and the Connect flow are the dashboard agent's. A real storage plug-in is needed to read video bytes for live uploads. Interrupted YouTube uploads restart rather than resume. Concurrency of several workers on one account is covered by an advisory lock and an atomic claim but was tested only on one connection.

## M7 notes: Approve + Tour (branch `m7-tour-connect`)

**Tour mode.** "Play tour" on the Map. 11 beats in scene-log order, 46.4 s: whole map 3.0 s, whole map with counters
2.0, Trend Research 6.0, Scripts and Hooks 6.0, AI Creators 5.0, finished videos (Edit panel: "before → now" pill and two
scrolling rows of clips) 5.0, Variants (base plus 20 side by side with hook text) 6.0, Publishing 3.0, Testing 4.0,
Approve (phone card) 4.0, whole map with closing call to action 2.4. The matching detail panel opens and the map dims;
"whole map" beats scale the entire map to fit above the tour band. Captions live in `apps/map/lib/tour/captions.ts`
(own wording, `{tokens}` filled by `tourFacts()` in `derive.ts`, an `empty` line when a beat has no data, sandbox wording
on Publishing; white-label "Tour opening line" and "Tour closing line" override the first and last). Counters roll
from the previous to the current real value and refresh from the database every 15 s while the tour runs. Controls:
pause/resume, previous/next, progress bar with clickable beat markers, 9:16 toggle, Exit; Space/K, arrows, Home, Esc;
reduced motion makes it a click-through. `window.hookyard.tour.goTo(beat)` / `.state()` drive it in tests.
`?tour=1&layout=portrait` is the 9:16 record layout (on a wide screen the tour runs in a centred 9:16 frame).

**Approve.** Phone-first cards: budget proposals with the winning variants (player, 3 s hold, CTR, budget, proposed
increase), post batches with per-platform counts for that batch, claims needing a call; Approve / Not yet / Review.
Optimistic: the card moves at once, the server write follows (Postgres), a failure puts it back with the error.
SANDBOX note: "approving queues work; nothing is posted or spent". `is_demo` and `is_simulated` rows are labelled
wherever their numbers appear (approve cards, Testing table, video sheet). `is_simulated` is read from the catalogue only
when the column exists (expected from the engine's migration 006); the Map adds no such column itself. Installable:
`manifest.webmanifest` (start URL `/approve`) and icons drawn in code from Hookyard's mark (`lib/mark.tsx`); the proxy lets
the manifest and icons through before sign-in (they carry no data).

**Video players.** A tile with a media URL (`variants.meta.public_url`, `meta.media_url`, then `storage_uri`) plays a muted
preview on hover/focus/first tap and opens a sheet with the full player, script, hook letter and text, gate results
(`variants.gates`) and the "AI-generated presenter" flag. `lib/media.ts` accepts only plain http(s) URLs (no credentials,
no markup characters, used only as `src`); `stub://` and anything else keeps the placeholder tile.

**Connect.** `/connect` (owner only): TikTok, Instagram Reels, YouTube Shorts, Meta Ads cards with state (not connected,
connected, needs audit, token expired), next step and official URLs. The button posts to `/api/connect/<provider>`, a
clearly marked placeholder (HTTP 501): no OAuth flow, no password or token fields. Migration
`007_platform_accounts.sql` (additive) builds on the account tables of 006 rather than adding a second one: it adds
`display_name` to `platform_accounts` and `ad_accounts`, `key_version` to `platform_credentials` (a sealed token must
carry one), and the view `connect_accounts` (provider, profile, external account id, display name, state, scopes,
has_token, key version, expires_at). States: not connected / connected / needs audit (TikTok or YouTube account not
audited) / token expired (status or credential expired). `lib/tokens.ts` seals tokens with AES-256-GCM (Web Crypto)
using `HOOKYARD_TOKEN_KEY`, binds them to provider, profile and account, stores them in
`platform_credentials.access_token_enc` / `refresh_token_enc` with the key version, and refuses to store anything
without the key (unit tests use a throwaway key). The engine's `credentials` interface (M6) can read these rows when a
real implementation is written.

**M6 data on the Map.** Per-platform counts are posts (one variant per account per base video organically since 006),
not variants x 3. Post states `publishing` and `rate_limited` count as queued; `needs_audit`, `auth_expired` and
`rejected` are shown as "held for you" in Publishing. Post batches show posts per platform and the ad-test spend they
allow (`payload.ad_test.max_total_usd`); budget proposals use `payload.winner_test_ids` when present. `ad_tests.is_simulated`
(006) labels simulated rows.

**Status strip.** Bottom of every page: sandbox; GPU spend this month (cost_ledger slots avatar, voice, gpu, lipsync) of
the cap; queue depth (jobs queued or running); last heartbeat (newest agent_log line, "demo row" when it is a demo
line); weekly capacity from the global setting `engine_weekly_capacity` (the engine should write it after M3's
measurement: a number or `{videos, measured_at, note}`). Missing values say "not measured yet".

**Checks.** Lint clean; vitest 60 passed and 18 skipped without a database, 78 passed with a local Postgres 16 against migrations 001 to 007 (engine pytest 307 passed with 007 applied)
(`HOOKYARD_TEST_DATABASE_URL`); `next build` green. Also fixed a pre-existing failure in `postgres.test.ts` (it inserted
three variants of one video with the same hook, which migration 005's unique index forbids) and a narrow-screen overflow
of the lower Map panels. Screenshots (headless Chrome, local Postgres with the demo seed plus three synthetic test clips
served locally) are in `hookyard-shots/m7/` in the build workspace (not committed).

**Limits.** Tour timing is fixed per beat (no per-element choreography inside a beat beyond the clip rows and counters).
The base tile of the variant set plays Hook A's file (the base video's own file is not read separately). The status strip
shows "not measured yet" for GPU spend until the engine writes GPU cost_ledger rows, and for capacity until it writes
`engine_weekly_capacity`. The Connect page cannot connect anything until the owner's step in the Parking lot.
The login form and the connect route compare the request origin with the server's own origin: open the local server on
the same host name it reports (`localhost`), or sign-in is refused.

## M8 notes: integration and the real rehearsal (branch `m8-integration`)

**Wired chain** (one job chain, real plug-ins chosen by config, each stage reading the previous stage's rows and files):
`trends.scan` (seed) -> `scripts.hooks` + `scripts.scripts` (Gemini, shot notes, two-stage claims check) -> `creators.cast` (presenter + voice cast together) -> `voice.synthesize` (Kokoro on the runner: the script read beat by beat with word timings, plus one read per alternative hook; re-read up to twice at 0.85-1.15x pace so the finished video lands in the 20-32 s gate) -> `creators.render` (long-running, outside the job transaction: body cut into chunks between beats on the 25 fps grid, plus one clip per hook, all sent as one batch to one warm Modal container; every finished clip is stored at once under a key made from presenter, engine and audio, so a retry never pays twice; estimate checked against `HOOKYARD_MODAL_MAX_USD` = $0.90 before any call; SyncNet score; face position for framing) -> `edit.compose` (face-centred head-and-shoulders crop, a slow drift on every presenter piece and a different punch-in per beat, cutaways of the demo product images on the point beats, captions, AI label, gates) -> `variants.make` (hook clips from Creators; one variant per distinct hook text) -> storage (`modal_volume`: media URLs and keys on `videos` and `variants`, `meta.media_url`) -> `publishing.queue` (sandbox) -> owner approval -> `publishing.post_approved` / `tick` / `post_one` -> `testing.start` / `evaluate` (simulated, flagged) -> budget proposal -> owner.

**Interface fixes.** `Storage.read_uri()` (stages pass URIs; the Modal Volume plug-in reads its token URLs directly; live upload can now read video bytes); `Avatar.render_many / estimate_usd / usage / sync_score`; hook clips travel from Creators through Edit to the Hook swapper (`payload.hook_clips`, `variant_hook_ids`), and the fallback path uses the presenter's cast voice and external id (it used the default voice and the database id); `queue.claim(profile_id=...)`; long-running handlers complete their own job in one short transaction; Modal seconds become `cost_ledger` rows (slot `avatar`, which the Map counts as GPU spend) and are written after the job even when the stage fails and rolls back; every job writes the global `engine_heartbeat` setting (and keeps its lock fresh during long calls); a `sandbox_only` approval is refused for any live send; `simstats` gives a 3-variant test one true winner; edit cuts snap to measured pauses (recognised word times were a word off); the voice limiter sits at -2.5 dBTP (AAC overshoot took -1.5 to -0.6 dBFS); pauses are trimmed less when a read is short.

**Rehearsal runs** (`status/m8-rehearsal-dev.json`, `status/m8-rehearsal.json` on `ci-status`; samples in `m8/` on `samples`):

| Run | What happened |
|---|---|
| dev 48616662361 | Throwaway schema, stub brain, `dev_mix` presenter (only the 3.5 s hook clip filmed on Modal, $0.06). Whole chain green: 1 base + 3 variants, gates all pass, posts sandboxed, simulated 48 h test (Hook C winner at 48 h, B paused), budget proposal pending. SyncNet on the real clip: confidence 7.52 at offset 2 frames (pass). |
| real 48620620331 | Live database, new profile `m8-rehearsal` (id 2, "M8 rehearsal: Fernwick Lamp Co (DEMO, fictional)"). Gemini: 11 calls (1 retry), 12 hooks approved, 1 of 3 scripts approved. 8 clips (32.8 s of footage) sent as one batch; the batch took **4,598 container-seconds** and hit its 4,600 s budget with 7 of 8 clips done ($0.80 by our estimate). The stage failed (TimeoutError), no video. |
| real 48638193214 | Resume to film the one missing clip: **Modal refused: "workspace billing cycle spend limit reached"**. Nothing spent. |
| real 48639270004 -> 48645407797 | Filming switched off (`HOOKYARD_FILM_CACHED_ONLY`): edit, variants, storage, database and sandbox publish from the 7 stored clips. Fixed on the way: duration (read too short after trimming) and peak (-0.6 dBFS). Final: base video 20.93 s, all ten gates pass (WER 0.0, caption coverage 65/65 words, -16.3 LUFS, peak -2.4 dBFS), cutaway + picture-in-picture product shots; Hook A variant 21.0 s, gates and join checks pass. Hook B was the same sentence as Hook A ("This lamp is priced under $30."; two claim rewrites landed on the same words), so it was dropped; Hook C's clip was never filmed. Post batch (3 organic posts, 1-variant ad test) **pending for the owner**. |

Rows on the live database for profile `m8-rehearsal`, all `is_demo`: brand_kits 1, trends 40, hooks 12, scripts 3, avatars 8, voice_tracks 1, videos 1, variants 1, platform_accounts 3 (sandbox placeholders), posts 3 (awaiting approval), approvals 1 (pending), agent_log 51, cost_ledger 2 ($0.80 + $0.0004), jobs 9. The seeded Fernlight demo profile was not touched (every claim was limited to this profile). Lip-sync on the real footage: SyncNet could not run (spend limit); the free proxy (mouth opening vs loudness) gives r = 0.30 against a null of 0.11 (pass, weak).

**Honest look at the finished video.** A recognisable, synthetic woman talking to camera in a living room, framed head and shoulders; lips move with the words (MuseTalk only animates the mouth region, so the face is otherwise very still apart from the small idle sway and the edit's drift and punch-ins); captions are clean; the product cutaway is a flat demo drawing labelled DEMO. It reads as a talking still photo more than as a filmed person, and the CPU footage is soft once scaled to 1080x1920. Good enough to judge the pipeline, not to post.

**Measured capacity (CPU, from the real batch).** 4,598 container-seconds for 28.9 s of finished footage (7 clips; the 8th was cut off) = **about 157 container-seconds per second of footage**, 1.7x slower than M3's 94 on a 3.7 s clip. At Modal list prices that is about $1.64 per footage minute and $2.33 per base video with 20 hooks (85 s): **$5 a month = 0.5 base videos (9 finished videos) a week; $30 a month = 2.9 base videos (59 finished) a week**, against the plan's 62 base videos (1,240 finished). Written to the `engine_weekly_capacity` setting (9 videos, with the $30 figure and the note "upper bound") and to `status/m3-capacity.json` (`m8_measured`). **These are upper bounds**: Modal's own meter stopped the account at its $5 cycle limit while our ledger estimates $1.56 in total, so real billing ran at least about 3x our estimate (cause not found: possibly image builds, Volume storage of 15.6 GiB, the always-on file endpoint, or containers billed for more cores than declared). **GPU capacity is unmeasured: the account has no payment method, so no GPU function can run.**

**Engine tick.** `engine-tick.yml` runs every 30 minutes (and on dispatch or `ci/triggers/engine-tick`): sweeps approvals decided on the Map (an approved post batch without its job gets `publishing.post_approved`; an approved budget move gets `testing.apply_budgets`), then runs only publishing and testing jobs for up to 4 minutes, with no Modal or Gemini keys and sandbox forced on; it does nothing but read when there is no work (first run: 0 due, 0 swept, 1.7 s). **GitHub runs `schedule:` only from the default branch, so the 30-minute schedule starts once this workflow is on `main`.**

**Not done / unsure.**
- Planned 3 variants, made 1 (above); the dashboard counts show the truth (1 base, 2 finished videos). The other 19 of the plan's 20 are not made and not faked.
- The live database rehearsal has no simulated test and no budget proposal: with 1 variant the test cannot pick a winner (it needs 3), so the post batch is left for the owner instead. The simulated 48 h test, winner and budget proposal are proven in the dev rehearsal and in M6.
- Media links point at the Modal file endpoint, which is itself a Modal function: **while the billing-cycle limit is reached, the Map's video previews will not load** (they will when the cycle resets or a card is added).
- Not a "whole simulated week" and no second profile from scratch (plan's M8 definition); the money for footage is the limit.
- The idle motion restarts at every chunk; chunks are cut where the edit cuts anyway, so it is hidden by the punch-in, but it is a real seam.

## Cost ledger

All spend is capped at $0 (`HOOKYARD_COST_CAP_USD=0`). Paid plug-ins refuse to run.

| Date | Slot | Plug-in | Amount (USD) | Note |
|---|---|---|---|---|
| - | - | - | 0.00 | Nothing spent before M3 |
| 2026-12-10 | gpu (Modal, CPU only) | M3 bake-off, faces, deploys | see `status/modal-ledger.json` | Modal free credit, not cash. Running total is kept by the ledger on `ci-status`; M3 cap $3 enforced in code |
| 2026-12-10 | avatar (Modal, CPU only) | M8 rehearsals: dev 3.5 s clip ($0.06), real batch of 7 clips ($0.80), SyncNet calls | 0.86 (estimate) | M8 sub-cap $1.50 enforced in code (`gpu/budget.py MILESTONE_CAPS`); booked in `cost_ledger` for the rehearsal profile. Ledger total $1.56 of $3. **Modal's own meter reached the account's $5 billing-cycle limit**, so the estimates undercount |

Total cash to date: **$0.00** (Modal spend comes out of the free monthly credit; the ledger is the source of truth for how much)

## M3 notes

**State in one line:** the whole voice + presenter chain works and is measured on Modal CPU; the GPU half of the bake-off is blocked until the owner adds a payment method on Modal.

### What was built
- **Voice** (`plugins/voice/kokoro.py`, `modal_kokoro.py`, `_kokoro_core.py`): Kokoro-82M (Apache-2.0), 12 voices (US/UK, women/men), WAV plus word start/end times. Runs on the GitHub Actions runner for free (measured real-time factor 0.97 there, about 0.4 on a faster CPU), or in a Modal CPU function (`hookyard-voice`). **Voice caster** (`engine/hookyard_engine/casting.py`, `Voice.cast_voice`): presenter id + voice group -> the same voice every time. The Creators and Voice departments now use it, and Creators refuses footage without the AI flag.
- **Faces** (`gpu/app_faces.py`, `plugins/avatar/presenters.json`): 8 fictional adult presenters (ages mid-20s to 60s, mixed genders and looks, plain home backgrounds), SDXL base 1.0. Generated on CPU: p01 (20 steps, verified). A second run (p02-p04, 16 steps) completed two face calls (about 480 s each) and the third was cancelled by the budget timeout, so the run is recorded as `faces@cpu_last_failure` (TimeoutError); p02 and p03 are probably in the Volume but were not verified and are not on the `samples` branch. Stored in the `hookyard-data` Volume at `/presenters/<id>.png` with a JSON sidecar (`synthetic: true`, prompt, seed, licence). CPU cost: about 540 s and $0.10 a face at 20 steps; a T4 would be roughly 30 s a face.
- **Talking presenter engines** (`gpu/app_musetalk.py`, `app_latentsync.py`, `app_echomimic.py`): portrait + WAV in, 720x1280 MP4 out, the portrait turned into an idle base clip (slow push-in and sway), `ai_generated_presenter` in the MP4 metadata. InsightFace (non-commercial) and DWPose/mmcv are replaced by MediaPipe Face Mesh. Each has a T4 variant and (MuseTalk, LatentSync) a CPU variant (`HOOKYARD_DEVICE=cpu`, apps named `*-cpu`).
- **Plug-ins**: `avatar/modal_presenter` (engine and device by config, refuses without `HOOKYARD_MODAL_GPU_S`), `storage/modal_volume` (Volume + read-only endpoint `gpu/app_storage.py`). Stubs stay the default; all 150 tests run on stubs.
- **Spend guard** (`gpu/budget.py`, `ci/modal_ledger.py`): Modal list prices (T4 $0.000150/s, CPU $0.0000131/core/s, memory $0.00000222/GiB/s, Volumes $0.09/GiB-month) + 10% margin. Every run reserves its worst case on `status/modal-ledger.json` before starting and refuses past $3; settles to the measured cost after; a crashed run keeps its reservation. Every Modal function has a timeout and a 2 s scaledown; every model call gets a timeout from the run's remaining container-seconds and is cancelled when it runs over. Volume storage is booked as it accrues.
- **Lip-sync check**: two measures. (1) SyncNet confidence and offset (LSE-C/LSE-D, the evaluator that ships with LatentSync, run on CPU in the `SyncEval` class on a face crop): pass = confidence >= 3 and offset within 3 frames; real talking video usually scores about 6 to 8. (2) A weak proxy: mouth opening (MediaPipe) vs voice loudness correlation (`ci/m3_sync_score.py`, its weaknesses written at the top). SyncNet is the one used to pick.

### Bake-off (same 3.7 s line, presenter p01, voice `bf_emma`, all on an 8-core Modal CPU container)

| Engine | Licence | Ran? | Container s per s of footage | Est. cost per footage minute | SyncNet conf (offset) | Proxy r |
|---|---|---|---|---|---|---|
| MuseTalk 1.5 | MIT | yes (CPU) | 93.6 | $0.98 | 5.16 (2 frames): pass | 0.13: fail |
| LatentSync 1.5 (10 steps, DeepCache) | Apache-2.0 / OpenRAIL++ | yes (CPU) | 160.3 | $1.67 | 8.53 (0): pass | 0.60: pass |
| EchoMimic v1 acc | Apache-2.0 | no: GPU only, account cannot run GPUs | - | - | - | - |

- **Winner: MuseTalk 1.5; fallback: LatentSync 1.5** (rule: cheapest per footage minute among engines that pass SyncNet). LatentSync's sync is clearly better (8.5 vs 5.2) and its mouth shapes look crisper in the samples, at 1.7x the cost; with a GPU the order may change, so re-run the bake-off on a T4.
- These are CPU numbers. Expect a T4 to be far faster per dollar: a T4 container costs only 1.34x an 8-core CPU container per second, and MuseTalk is advertised as real-time on a V100. That is an expectation, not a measurement.
- 5-second runs were not done on CPU: the 3.7 s line kept each call inside the 900 s per-call cap and the $3 budget. The bake-off workflow takes `clip_s: 5` for the GPU re-run.

### Capacity (measured on CPU; from `status/m3-capacity.json`)
Plan maths: one base video = 25 s + 20 hooks x 3 s = 85 s of presenter footage; one container start per base video; cached weights' storage taken off the credits first.

| Engine on CPU | Credits | Footage minutes / month | Base videos / week | Finished videos / week (x20) | Share of plan's 62 base videos / week |
|---|---|---|---|---|---|
| MuseTalk (winner) | $5 | 4.7 | 0.8 | 15 | 1.2% |
| MuseTalk (winner) | $30 | 30.0 | 4.9 | 98 | 7.9% |
| LatentSync (fallback) | $5 | 2.7 | 0.4 | 9 | 0.7% |
| LatentSync (fallback) | $30 | 17.6 | 2.9 | 57 | 4.6% |

Plainly: **on CPU, free credits buy at most about 5 base videos a week (about 100 finished variants) at $30, and under 1 a week at $5.** That is nowhere near 1,000+ a week. The GPU number is the one that matters and is still to be measured.

### Decisions
- Kokoro-82M for voice (Apache-2.0, CPU, word timings); Piper not used (GPL code, mixed voice licences).
- SDXL base 1.0 for faces (OpenRAIL++, open download); FLUX.1-schnell is gated, SDXL-Turbo is non-commercial.
- Shortlist MuseTalk, LatentSync, EchoMimic; reject SadTalker (BFM), Hallo/Ditto (InsightFace), Wav2Lip, Sonic, FLOAT (non-commercial). Full table: `docs/MODELS.md`.
- T4 only (L4 needs a payment method; the T4 does too, as it turned out). Python 3.11 images (Modal 1.7 dropped 3.10).
- SyncNet confidence decides lip-sync pass; the loudness proxy is kept as a second, weaker signal.
- CPU variants added so the chain could be proven without a GPU. They are a stopgap, not the production path.

### How to resume once a payment method is on the Modal account
1. Push `ci/triggers/modal-deploy.json` with `{"apps": ["faces", "musetalk", "latentsync", "echomimic"], "device": "t4", "nonce": <new>}`. Check `status/modal-deploy.json`.
2. For each engine push `ci/triggers/m3-bakeoff.json` with e.g. `{"candidate": "musetalk", "device": "t4", "budget_gpu_s": 300, "clip_s": 5, "presenter": "p01", "repeat": 2, "nonce": <new>}` (try `clip_s: 3` first). Results land in `status/m3-bakeoff.json`, the capacity in `status/m3-capacity.json`, clips in `samples` under `m3/`.
3. Faces on T4: `{"candidate": "faces", "device": "t4", "budget_gpu_s": 600, "nonce": <new>}` regenerates the 8-face gallery with the tighter framing.
4. Delete unused engines' weights to stop storage charges: `{"candidate": "cleanup:echomimic", ...}`.

### Not done / unsure
- GPU bake-off and GPU capacity: blocked (payment method).
- EchoMimic never ran. Its image needs one rebuild (`av` pin fixed).
- Only p01 is verified of the 8 faces (p02/p03 probably exist in the Volume; CPU is slow). The runner treats a budget timeout on the last face as a failure of the whole run; it should keep the faces already made. p01.jpg was dropped from `samples` by the old replace-folder push (now merge); framing of p01 is wider than head-and-shoulders (prompt tightened for later faces).
- The `modal_presenter` plug-in is wired and unit-tested on its refusal paths, but the full pipeline has not been run with it (the bake-off calls the engines directly).
- Whether Modal bills image builds: unknown; the ledger books them anyway as CPU time.

## Gemini notes

What finally worked (M2, 2026-12-10, real calls inside GitHub Actions; probe result is `status/gemini-probe.json` on `ci-status`; reviewer calls use temperature 0 since M2b):

- Endpoint: `POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent` with header `x-goog-api-key`. **The M0 path was right.** The newer `/v1beta/interactions` endpoint was not needed.
- Model: **`gemini-3.8-flash` (the M0 default) is listed but is not usable on this key**: it answered HTTP 503 ("high demand") and later HTTP 429 `RESOURCE_EXHAUSTED` with a retry delay of about 17 hours (free quota used up). `gemini-3.5-flash-lite` answered every call and is now the default (`HOOKYARD_GEMINI_MODEL`). `gemini-2.5-flash` is retired for new users (HTTP 404 telling us to use `gemini-3.5-flash-lite`). `gemini-3.5-flash` returned 429 with a very long retry delay as well.
- Structured (JSON) output: all three request shapes worked on `gemini-3.5-flash-lite`: `generationConfig.responseFormat.text = {mimeType: "APPLICATION_JSON", schema}` (the shape in Google's October 2026 structured-output page), the older `generationConfig.responseMimeType = "application/json"`, and plain prompting. The plug-in tries `response_format`, then `legacy`, then `prompt`, moving down only on HTTP 400, and remembers what worked (`json_style` in the smoke result: `response_format`). Pin one with `HOOKYARD_GEMINI_JSON_STYLE`.
- Overload: HTTP 503 is common on the free tier (on some runs half the requests). The plug-in retries with backoff (8, 16, 32, 64, 90 s; honours the server's `retryDelay`), skips waiting when a retry delay is over 2 minutes (quota gone), and falls back to `HOOKYARD_GEMINI_FALLBACK_MODELS` (default `gemini-3.7-flash,gemini-3.1-flash-lite`; fallback never needed to succeed in the last run). A hard cap of 60 requests per process (`HOOKYARD_LLM_MAX_CALLS`) and a 4 s gap between requests (`HOOKYARD_LLM_MIN_INTERVAL_S`) keep it polite. One full smoke run uses about 12 to 17 requests, 5 to 8 of which are retried 503s.
- Free-tier rate limits are not published where I could read them (Google's docs hosts `ai.google.dev` and `developers.google.com` are refused from this workspace; I used search snippets and cached fetches). Observed only: requests are accepted at one per 4 s.
- Quality caveat found in testing: the small model used as LLM claims reviewer is inconsistent (it once let "costs less than your textbook" through). So the reviewer must also name every product statement and the allowed claim that covers it, and the engine verifies that mapping itself; comparisons ("better/cheaper than ...") were added to the regex gate. Both stages are still imperfect: treat approved copy as a draft that a human approves before anything posts (nothing posts in sandbox mode).

## M2 notes

- **Scripts and Hooks**: `departments/scripts.py`. One brief gives 50 hooks (2 requests of 25) over the angles in `angles.py`: price, problem, curiosity, how-to, comparison, myth, routine; duplicates and unknown angles are dropped; a shortfall triggers one top-up request. Real, attributed reviews from the brand kit are added as extra `review` hooks. Then one script (hook + body + call to action, about 25 s spoken, first 3 seconds marked by `scripts.first_3s_end`) is written for the first approved hook of each angle group in one batched request. Only the first `base_videos` approved scripts go on to Creators.
- **Claims checker, two stages** (`checking.py`): regex gate (`claims.py`), then one batched LLM review, then one batched rewrite for failures, then both stages again; a second failure is dropped with all reasons kept (`reject_reasons`, `stages`, `original_text`, `rewrite_attempt`). If the reviewer returns no verdict, the item is not approved.
- **Real reviews**: brand kit `extra.reviews = [{quote, author, source, url?}]`. A review needs a named author (not "customer") and a source. It is shown only as `"quote" - Author, Source`, verbatim (excerpts with `...` allowed, in order), never rewritten, never sent to the LLM for rewriting. A quoted span that is not a supplied review is judged as normal text, and an attributed quote that is not a supplied review is rejected. Claims inside a real review must still be on the allowed list.
- **Trend Research**: slot plug-ins `seed` (hand-written library in `plugins/trends/seed_library.json`, 40 formats and hook structures, labelled "seed library, not live", no numbers, evidence `seed`), `youtube`, `meta_ads`, and `auto` (runs every source that is configured: live rows first, then seed). Trend rows carry `source`, `evidence` (link or `seed`) and `observed` (real numbers or null). No site is scraped and no video is downloaded. Select with `HOOKYARD_TRENDS=auto` (default stays `stub`).
- **Migration** `db/migrations/002_scripts_trends.sql` (additive). CI and the smoke workflow now apply every file in `db/migrations/`.
- **Smoke workflow** (changed in M2b, see below): results: `status/gemini-probe.json`, `status/pipeline-smoke.json`, `status/pipeline-sample.json` on `ci-status`.
- Research done for the trend sources (official docs read via cached fetches, 2026-12): YouTube `videos.list` with `chart=mostPopular` works with an API key, 1 quota unit per call, no Shorts flag in the API (we keep videos of 60 s or less); Meta `ads_archive` needs identity confirmation plus an app token and returns commercial ads only for EU reach; TikTok Research API is academic and non-profit only.
- Not done on purpose: no comment-reply or music features, no live YouTube or Meta call (no keys). The daily trend schedule was added in M2b (below).

## M2b notes: Scripts and Hooks quality pass (branch `m2b-script-quality`)

What changed, by review finding:

1. **Scripts** (`plugins/brain/_llm.py`, `departments/scripts.py`). A script is now: hook, then a situation (2 sentences the viewer recognises), two points that show rather than assert, then a specific call to action, each beat with a shot note (what is on screen). The small model ignored a bare word total (run 2: 35 to 40 words) and drifted with word budgets (runs 4 and 5: 59 and 56 on average), so the prompt now fixes the sentence count per beat (situation 3 sentences, two points of 2 sentences, one call to action), which it follows (run 6: 69 to 78 words, so the average sits near the top of the 60 to 75 band; lowering `SCRIPT_TOTAL_WORDS` a few words is the first thing to try if it drifts above 75). Length is enforced in code: outside 55 to 80 spoken words (aim 60 to 75, about 23 to 29 s) means one rewrite (which is told the words per beat), then the script is rejected. The same shape check also requires every beat to have a shot note, a call to action of 8 or more words that is not generic ("follow for more", "check the details"), and it runs the claims regex over the shot text, so on-screen text cannot carry a claim the voice may not. The reviewer sees the shot notes too (`on_screen`). Shot notes are stored in `scripts.shots` (migration `003_script_shots.sql`, additive) as `[{beat, line, shot}]` for the edit stage.
2. **Hooks.** The hook prompt now gives craft guidance per angle, the four techniques (pattern interrupt, specific detail, open loop, direct address; the writer names the technique used), flat-versus-sharp examples from an unrelated product, 5 to 9 words, a banned-opener list, and a request to vary sentence shape and to rank its own hooks within each angle (`rank`, 1 = best). The engine keeps the rank in `hooks.stages.writer` and writes the script for the best-ranked approved hook per angle, not just the first. In code: hooks that start with a filler opener (`checking.FILLER_OPENERS`), run over 13 words, or merely read out an allowed claim are dropped before checking. No claims check was loosened.
3. **Reviewer.** Temperature 0 for review calls (Gemini accepts it). The prompt is now a lettered rubric (A testimonial, B outcome promise, C unlisted product claim) with ALLOW and REJECT example lines, an explicit rule that instructions are never testimonials, and the engine still verifies every product statement it is told about. New in the engine: a statement must also share a content word with the allowed claim it is mapped to (number words and `$` are normalised), so a reviewer cannot pass "costs less than a pizza" by mapping it to "Priced under $30". The regex gate now also treats performance numbers ("12 hours", lumens, watts) and a few feature words (waterproof) as claims. A labelled set of 30 lines is in `ci/reviewer_lines.json`; unit tests check the offline gates against it, and the smoke run sends 10 of them to the real model twice and reports `reviewer_consistency` (agreement between the two runs, accuracy against the labels, ids of false rejects and false passes) in `pipeline-smoke.json`.
4. **Demo review label.** A brand-kit review may carry `label` (for example "demo fixture, not a real review"). The label is kept in the stored hook (`hooks.text`, `hooks.quote.label`) and on screen (the hook shot note of the script says so) but is not spoken and is not sent to the reviewer. The reviewer receives `review: {quote, author, source}` as separate fields and judges the quoted words, not the attribution. Note: claims inside a real review must still be on the allowed list, so a quote that says "the battery lasts all week" is rightly rejected unless that is an allowed claim; the demo fixtures were rewritten to quote only allowed claims.
5. **Housekeeping.** Smoke workflow: the real-model job runs only on `workflow_dispatch` or when `ci/smoke-trigger.txt` (or `ci/probe-trigger.txt`) changes; the Gemini probe runs only on `workflow_dispatch` or when `ci/probe-trigger.txt` changes (otherwise the model from the last probe on `ci-status` is reused). To run it from a branch: change `ci/smoke-trigger.txt` and push. A daily `schedule:` (04:23 UTC) runs the new `trends-daily` job: a trend scan only (no LLM call) on the seed library plus any live source whose key exists, published as `status/trends-daily.json`. GitHub only runs `schedule:` from the default branch, so it starts once this is merged to `main`. Hook top-up: after checking, if fewer than 50 generated hooks are approved, exactly one extra generation call (at most 25 hooks, and its own single review call, no rewrite) runs; the count is `hooks_topped_up` in the smoke result.

Smoke results (real Gemini `gemini-3.5-flash-lite`, fictional brand; each run is one workflow run):

| Run | Commit | Calls (503s) | Script words avg | Scripts approved | Review-quote script | Reviewer agreement / accuracy |
|---|---|---|---|---|---|---|
| M2 baseline | `6f8dbc5` | 14 (5) | 44 (one sample) | 6 of 8 | none ever approved | not measured |
| M2b run 1 | `e5779ce` | 52 (43) | scripts job died on 503s | - | - | - |
| M2b run 2 | `5e2dd41` | 18 (7) | 39.5 | 0 of 8 (too short) | no | 1.0 / 1.0 |
| M2b run 3 | `b6513a6` | 12 (1) | 66.2 (62 to 71) | 8 of 8 | yes | 1.0 / 1.0 |
| M2b run 4 | `0fbf166` | 15 (2) | 59.0 (55 to 71) | 8 of 8 | yes | 1.0 / 1.0 |
| M2b run 5 | `109dca2` | 17 (6) | 55.9 (50 to 61) | 7 of 8 | yes | 1.0 / 1.0 |
| M2b run 6 (final) | `c9cec7c` | 30 (17) | 73.5 (69 to 78) | 8 of 8 | yes | 1.0 / 1.0 |

Known limits: script copy is structured but still uneven (run 6 produced "The main room light is too loud."); the free tier's 503s make run time vary from 2 to 25 minutes (run 1 lost its scripts job to them); the reviewer check is 10 lines twice, so "agreement 1.0" is a small sample, not proof. Hook craft is better than M2 but a small free-tier model still writes some flat or slightly awkward lines; a stronger model would help (the better Gemini models were out of free quota). Everything approved is still a draft for a human to approve before anything posts.

## Gemini notes from M0 (superseded by the section above)

- Plug-in: `plugins/brain/gemini.py`. Key from `GEMINI_API_KEY`; model from `HOOKYARD_GEMINI_MODEL`.
- M0 assumed `gemini-3.8-flash` and the `generateContent` path from memory; both are resolved above.
