# Platforms: what M6 implements, what each platform requires, what the owner does after the build

Written 2026-12-10 for M6 (branch `m6-publish-testing`). **Nothing here has ever been sent to a platform.** No developer app, token or ad account exists yet; every adapter was proven against fakes and in sandbox (`status/m6-sandbox.json` on `ci-status`).

## How to read the evidence labels

- **verified** = read on the platform's own current documentation page from this workspace during M6 (the page is named).
- **from memory, verify** = not confirmed from a current page. Either the doc host was refused from this workspace (`PROVENANCE_REQUIRED`: the person did not answer the permission prompt, so the page was never fetched) or the page did not say. Treat these as the first things to check in Window 2.

Pages that could be read: TikTok `content-posting-api-reference-direct-post` and `content-sharing-guidelines`; YouTube `videos/insert` reference and `determine_quota_cost`; Instagram `content-publishing`; Meta `marketing-api/guides/videoads`.
Pages that were refused and are therefore **not** verified: TikTok `...reference-query-creator-info`, `...reference-get-video-status`, `content-posting-api-get-started` (the audit steps); YouTube `quota_and_compliance_audits` and the live `videos.insert` guide for resumable uploads; Meta Marketing API references for campaigns, ad sets, ads, insights and rate limits.

## Rules the code enforces for every platform (not negotiable)

1. **Nothing goes live.** `HOOKYARD_SANDBOX` defaults to on. In sandbox every adapter builds the exact request sequence, records it in the sandbox recorder (method, URL, JSON/form fields, byte range of the file; the token is shown as `<token redacted>`) and sends nothing: the sandbox Sender has no transport object at all. The live Sender cannot even be constructed while sandbox is on, only talks `https` to an allow-list of hosts (`tiktokapis.com`, `tiktokcdn.com`, `graph.facebook.com`, `graph-video.facebook.com`, `rupload.facebook.com`, `googleapis.com`) and reads the token from a `credentials` object only.
2. **Approval first.** `publish_post`, `upload_creative`, `start_test` and `change_budget` each start by loading an `approvals` row and refusing (`ApprovalRequired`) unless it exists, belongs to the profile, has the right kind (`post_batch` for posts and for creating and starting a test, `budget_move` for money moves), is `approved` and covers the video (and, for money, the exact test and an amount not above the approved one). This is checked in the adapter layer before the sandbox branch, so it still holds when sandbox is later turned off.
3. **AI disclosure.** Every payload builder takes the post's disclosure flag and refuses (`DisclosureRequired`) an AI-presenter video without it. Fields: TikTok `post_info.is_aigc = true` (verified); YouTube `status.containsSyntheticMedia = true` (from memory, verify: the `videos.insert` page read in M6 does not mention it); Instagram: **no API field exists in the content-publishing page** (verified absent), so the caption gets the line "AI-generated presenter." and the video already carries the burned-in label from M4; Meta ads: same as Instagram (message line plus burned-in label; no field found). The M4 AI label stays burned into every video.
4. **No spam pattern.** The 20 variants of a base video are for ad tests only. Organic posting: at most one post per base video per account (unique index `posts_account_video_uniq`, the scheduler and the adapter all enforce it), at most `organic_daily_cap` posts per account per day (account setting, else `HOOKYARD_ORGANIC_DAILY_CAP`, default **3**; never above the platform limit), spread evenly through `HOOKYARD_POST_WINDOW` (default 09:00-21:00 in the account's timezone) with a per-account offset. When a tested winner exists the organic post uses it; otherwise accounts of one platform get different variants.
5. **A post row publishes once.** An atomic `update ... where state in (awaiting_approval, queued, rate_limited)` claims it; a second call raises `DuplicatePost`. A claim older than 10 minutes (a crashed worker) can be taken over, and an upload whose platform id was saved is resumed by status polling, never re-uploaded.

## Post states the dashboard can show

`awaiting_approval`, `queued`, `publishing`, `sandboxed`, `posted`, `failed`, plus the four actionable ones: **`needs_audit`** (the platform says this app is not audited: apply for the audit), **`rate_limited`** (a platform or our own cap said wait; `next_attempt_at` is set and the post is retried then), **`auth_expired`** (token missing, expired or lacking a scope: reconnect the account; `error_code = not_connected` while no credentials exist), **`rejected`** (the platform refused this video or request; fix it, do not retry). `posts.issue` repeats the reason; a post that went out privately because the client is unaudited has state `posted` and `issue = needs_audit`. Transient errors (5xx, timeouts) are retried per request with exponential backoff (2, 4, 8 s, 60 s cap, `Retry-After` obeyed) and never become a state unless retries run out, in which case the post goes back to `queued` for 15 minutes times the attempt number and becomes `failed` after 5 attempts. Rows made by the simulator carry `is_simulated` (see Ads).

---

## TikTok: Content Posting API, Direct Post (`plugins/publish/tiktok.py`)

| Item | Detail | Evidence |
|---|---|---|
| Flow implemented | 1 `POST https://open.tiktokapis.com/v2/post/publish/creator_info/query/` (privacy options). 2 `POST /v2/post/publish/video/init/` with `post_info` and `source_info {source: FILE_UPLOAD, video_size, chunk_size, total_chunk_count}` -> `publish_id`, `upload_url` (valid one hour). 3 `PUT <upload_url>` per chunk with `Content-Type: video/mp4`, `Content-Length`, `Content-Range: bytes first-last/total`. 4 `POST /v2/post/publish/status/fetch/ {publish_id}` until `PUBLISH_COMPLETE` or `FAILED`. | init, PUT headers and `creator_info` as a prerequisite: verified (direct-post page). The creator_info response fields and the status endpoint and values: from memory, verify. |
| Chunking | up to one chunk for files under 10 MB; otherwise 10 MB chunks with the last chunk absorbing the remainder (TikTok allows 5 to 64 MB chunks, last up to 128 MB) | from memory, verify |
| `post_info` | `title` (caption, 2200 UTF-16 characters max), `privacy_level` (`PUBLIC_TO_EVERYONE`, `MUTUAL_FOLLOW_FRIENDS`, `FOLLOWER_OF_CREATOR`, `SELF_ONLY`; must be one `creator_info` offers), `disable_duet/stitch/comment`, `video_cover_timestamp_ms`, `brand_content_toggle`, `brand_organic_toggle`, **`is_aigc`** | verified |
| AI disclosure | `post_info.is_aigc = true` labels the video "Creator labeled as AI-generated" | verified |
| Scope | `video.publish` (direct post); `video.upload` is the draft/inbox variant, not used | `video.publish` verified |
| Account | A TikTok account that authorises the app through Login Kit (OAuth). While the client is unaudited the posting account must be set to private. | verified (content-sharing-guidelines) |
| Rate limits | 6 init requests per minute per user access token (HTTP 429 `rate_limit_exceeded`); about **15 posts per day per creator account**, shared across all API clients and "may vary by creator"; unaudited clients: at most 5 users posting in 24 h | verified |
| Audit | Unaudited clients can only post `SELF_ONLY`. Audit means TikTok verifies compliance with its terms. The adapter forces `SELF_ONLY` for any account not marked `audited`, and maps `unaudited_client_can_only_post_to_private_accounts` to `needs_audit` if TikTok still says so. | restriction verified; the audit steps and form: from memory, verify |
| Error mapping | `unaudited_client_can_only_post_to_private_accounts` -> needs_audit; `spam_risk_too_many_posts`, `reached_active_user_cap`, `rate_limit_exceeded`/429 -> rate_limited; `access_token_invalid`, `scope_not_authorized` -> auth_expired; `invalid_param`, `url_ownership_unverified`, `privacy_level_option_mismatch`, `spam_risk_user_banned_from_posting` -> rejected; 5xx -> retry | codes verified; `FAILED` fail reasons (file/duration/frame-rate checks) from memory, verify |
| Not built | `PULL_FROM_URL` (needs a verified public domain), photo posts, TikTok Ads | |

**Owner steps after the build (Window 2):**
1. Create the developer account and app: https://developers.tiktok.com/apps/ . Add the products **Login Kit** and **Content Posting API**, enable the scope `video.publish`, register the redirect URL the Connect page shows.
2. Read the audit requirements and apply for the audit: https://developers.tiktok.com/doc/content-posting-api-get-started and https://developers.tiktok.com/doc/content-sharing-guidelines (the audit button lives on the app's page in the developer portal; from memory, verify). Public posting stays impossible until it clears; days to weeks.
3. Until then keep the posting account **private**; posts appear private only and the dashboard shows `needs_audit`.
4. Connect the account on the Connect page (the dashboard agent owns that flow; the token store is not built yet).
Shortcut if the audit is slow: a posting service whose own TikTok app is already audited (not built; would be a new plug-in).

## Instagram Reels: Instagram Graph API content publishing (`plugins/publish/instagram.py`)

| Item | Detail | Evidence |
|---|---|---|
| Flow implemented | 0 `GET /{ig-user-id}/content_publishing_limit?fields=quota_usage,config`. 1 `POST /{ig-user-id}/media` `media_type=REELS upload_type=resumable caption share_to_feed=true` -> container id. 2 `POST https://rupload.facebook.com/ig-api-upload/v24.0/{container-id}` with headers `offset: 0`, `file_size: N`, `Authorization: OAuth <token>`, body = the mp4. 3 `GET /{container-id}?fields=status_code` until `FINISHED` (docs advise once a minute for at most 5 minutes; `ERROR` and `EXPIRED` map to rejected). 4 `POST /{ig-user-id}/media_publish creation_id=<container id>`. Host `graph.facebook.com`, version `v24.0` (one constant). | all verified (content-publishing page). Resumable upload is documented "only for apps that use Facebook Login for Business". |
| Alternative not built | `video_url` of a publicly reachable file instead of the resumable upload | verified to exist |
| Permissions | Facebook Login for Business: `instagram_basic`, `instagram_content_publish`, `pages_read_engagement` (page access token). Business Login for Instagram: `instagram_business_basic`, `instagram_business_content_publish` (host `graph.instagram.com`, not built). `ads_management` and `ads_read` are added when the user has a Business Manager role on the Page. | verified |
| Account type | An Instagram **professional** account (Business or Creator). If the connected Page needs Page Publishing Authorization (PPA), publishing is blocked until it is done. | verified |
| Limit | "100 API-published posts within a 24-hour moving period", enforced at `media_publish`; the same page's carousel section says 50. The limiter uses **50 per account per 24 h** (the lower figure) plus the organic cap of 3. | verified (both numbers on one page) |
| AI disclosure | no API field in the page; caption line plus burned-in video label | absence verified |
| Error mapping | code 190 and 200-299 -> auth_expired; codes 4, 17, 32, 613 and subcode 2207042 (daily publishing limit) -> rate_limited; subcode 2207026 (unsupported format) and other 22070xx media subcodes, 400s -> rejected; 1, 2, 5xx and subcodes 2207001/2207003 -> retry | **from memory, verify** |

**Owner steps:**
1. Make the Instagram account professional (Business or Creator) in the Instagram app: Settings and privacy -> Account type and tools -> Switch to professional account.
2. Create or pick a Facebook Page and link the Instagram account to it (Page settings -> Linked accounts): https://www.facebook.com/pages/create
3. Create a Meta developer app: https://developers.facebook.com/apps/ . Add Facebook Login for Business (and the Instagram product), request `instagram_basic`, `instagram_content_publish`, `pages_read_engagement`. Use Standard access with accounts that have a role on the app while testing; **Advanced access needs App Review**: https://developers.facebook.com/docs/app-review/ (from memory: reviewing takes days and may need business verification: https://business.facebook.com/settings/security ).
4. Connect the account on the Connect page.

## YouTube Shorts: Data API v3 `videos.insert` (`plugins/publish/youtube.py`)

| Item | Detail | Evidence |
|---|---|---|
| Flow implemented | 1 `POST https://youtube.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status` with `X-Upload-Content-Length`, `X-Upload-Content-Type: video/mp4` and the metadata JSON -> session URI in the `Location` header. 2 `PUT <session URI>` with the file -> video resource (`id`, `status.privacyStatus`). | Upload URI and "metadata-only requests fail with 400" verified; `uploadType=resumable`, the headers and the Location flow: from memory, verify (the page did not mention them). |
| Shorts | no API flag. Vertical, up to 3 minutes, `#Shorts` in the title or description; the adapter appends `#Shorts` to the title (100 characters max) and description. | from memory, verify |
| Body | `snippet {title, description, categoryId 22}`, `status {privacyStatus, selfDeclaredMadeForKids false, containsSyntheticMedia true}`. If `privacyStatus` is omitted the default is public. | omitted-defaults-to-public verified; `containsSyntheticMedia`: from memory, verify |
| Scope | `https://www.googleapis.com/auth/youtube.upload` (also accepted: `youtube`, `youtube.force-ssl`, `youtubepartner`) | verified |
| Quota | `videos.insert` costs 1 unit in its own bucket: **100 uploads a day and 100 a minute per project**, daily quota resets at midnight Pacific. Per **project**, not per channel, so the limiter bucket is `youtube:project:post`. | verified (insert page and `determine_quota_cost`). Older documentation said 1600 units against a 10,000 pool; the current pages say otherwise. |
| Unverified project | Uploads from a Google Cloud project that has not passed the API compliance audit are locked **private** until audit. The adapter sends `private` for accounts not marked `audited` and, when public was requested but `privacyStatus` comes back `private`, records `issue = needs_audit`. | from memory and the plan, verify (the audit page was refused) |
| Error mapping | `quotaExceeded`, `uploadLimitExceeded`, 429 -> rate_limited; 401, `authError`, `insufficientPermissions`, `forbidden` -> auth_expired; `invalidVideoMetadata` and other 400/404/409 -> rejected; `backendError`, 5xx -> retry | from memory, verify |
| Not built | resuming an interrupted upload from the 308 `Range` offset (a transient failure re-sends the file to the same session URI), thumbnails, playlists | |

**Owner steps:**
1. Google Cloud project: https://console.cloud.google.com/projectcreate ; enable the API: https://console.cloud.google.com/apis/library/youtube.googleapis.com
2. OAuth consent screen (External, then publish to production so refresh tokens do not expire after 7 days) and an OAuth client: https://console.cloud.google.com/apis/credentials/consent and https://console.cloud.google.com/apis/credentials . `youtube.upload` is a sensitive scope, so Google asks for OAuth verification: https://support.google.com/cloud/answer/9110914
3. Submit the **YouTube API Services audit and quota extension form** to lift the private lock: https://support.google.com/youtube/contact/yt_api_form (from memory, verify the URL) and read https://developers.google.com/youtube/v3/guides/quota_and_compliance_audits (refused here).
4. Connect the channel on the Connect page.

---

## Ads: Meta Marketing API (`plugins/ads/meta.py`); TikTok Ads is a later plug-in

Design: one **campaign per base video**, one **ad set + one ad per hook variant**, each ad set with the same small **daily budget** (default **$5**, `HOOKYARD_TEST_DAILY_USD`) and the same targeting and schedule (48 h, `HOOKYARD_TEST_HOURS`), so the first 3 seconds are the only difference. The placement is Instagram Reels. `ad_tests.platform` is `reels` and `ad_tests.ad_platform` is `meta` (the dashboard already knows `reels`).

| Item | Detail | Evidence |
|---|---|---|
| Creative upload | `POST https://graph-video.facebook.com/v24.0/act_{ad-account-id}/advideos` (multipart `source`); `GET /{video-id}/thumbnails` for the required `image_url`; `POST /act_{id}/adcreatives` with `object_story_spec {page_id, video_data {video_id, image_url, message}}` | `advideos`, `adcreatives` on v24.0, `page_id` and `video_data {video_id, image_url}` verified (videoads guide); the thumbnails call and multipart upload: from memory, verify. Chunked upload (needed for very large files) not built. |
| Start | `POST /act_{id}/campaigns` (`objective OUTCOME_ENGAGEMENT`, `status PAUSED`, `special_ad_categories []`, `is_adset_budget_sharing_enabled false`), per variant `POST /act_{id}/adsets` (`daily_budget` in cents, `billing_event IMPRESSIONS`, `optimization_goal THRUPLAY`, `bid_strategy LOWEST_COST_WITHOUT_CAP`, targeting US 18+ Instagram Reels) and `POST /act_{id}/ads`, then `POST /{campaign-id} status=ACTIVE` | from memory, verify (references refused) |
| Stats | `GET /{campaign-id}/insights?level=ad&fields=ad_id,impressions,spend,inline_link_clicks,actions&date_preset=maximum`. **3-second hold rate = `actions[video_view]` (3-second plays) / impressions**; CTR = `inline_link_clicks` / impressions | the guide confirms `actions` and `video_view` exist but does not name a 3-second metric: from memory, verify. Meta may also expose `video_play_actions` and ThruPlay; check the number against Ads Manager "3-second video plays" once. |
| Budget change | `POST /{adset-id} daily_budget=<cents>`; a move to 0 sends `status=PAUSED` | from memory, verify |
| Permissions | `ads_management`, `ads_read`, `pages_read_engagement` | verified (videoads guide) |
| Access and limits | Marketing API access starts at a development tier with low call limits; **Standard access** to `ads_management` needs App Review and a history of successful calls. Rate limits are per business-use-case ("ads management"). A minimum daily budget applies per ad set (about $1 for impressions billing). | from memory, verify |
| AI disclosure | none found in the API pages; message line plus burned-in label | absence not verified for the Marketing API (only the Instagram page was read) |
| Cost reality | A winner needs about 1,000 impressions per variant (see the rule below). At a CPM near $9 (from memory, an assumption) one variant needs about $9 to $10, so a 20-variant test costs about $200 per base video over 48 h at $5 a day each. The reel's 62 base videos a week would be about $12,000 a week of testing. The owner must choose: fewer variants per test, only the best base videos, or accept slower decisions. Spending less does not make the rule decide sooner; it makes it wait (see below). | arithmetic on an assumed CPM |

**Owner steps:**
1. Business portfolio and ad account (billing set up, payment method added): https://business.facebook.com/ and https://adsmanager.facebook.com/ . Confirm identity if asked: https://www.facebook.com/ID
2. A developer app with the **Marketing API** product: https://developers.facebook.com/apps/ ; ask for `ads_management`, `ads_read` (Standard access through App Review: https://developers.facebook.com/docs/marketing-api/overview/authorization , from memory, verify).
3. Create a **system user** and a long-lived token, assign the ad account and the Page to it: https://business.facebook.com/settings/system-users (the token goes into the Connect page, never into chat or the repo).
4. Fill `ad_accounts.external_ref` (`act_...`) and `page_ref` on the Connect page.
5. **TikTok Ads** (later plug-in, not started): https://ads.tiktok.com/marketing_api/homepage and https://business-api.tiktok.com/portal/apps (from memory, verify).

### The winner rule (`platforms/hookstats.py`)

Metric: 3-second hold rate per variant, a Beta-Binomial arm with a uniform prior (posterior Beta(1 + views, 1 + impressions - views)). For variant *i* with baseline *b* = pooled hold rate of all the **other** variants (its own uncertainty is sampled too, 4,000 seeded draws):

- not enough evidence = `testing`, always: fewer than **1,000 impressions** (the standard error of a 30% rate is about 1.4 points there), fewer than **24 hours** (every hour of the day served; delivery varies by time of day), or fewer than 3 variants with data;
- **Winner** if P(p_i > b x 1.10) is at least **0.975**: confident the hook beats the field by a margin that matters, not merely differs;
- **Paused** if P(p_i < b x 0.90) is at least 0.975;
- otherwise **Testing**.

Why: with 20 variants a plain "p < 0.05 against the average" test produces about one false winner per test by luck; a posterior probability against a margin is readable ("97.5% sure") and the two guards stop a lucky early lead from deciding anything. A null simulation (20 identical hooks, 25 runs) gave zero winners; with a simulated field (3 true winners at 1.4x and 3 duds at 0.65x of a 30% rate) all 3 winners and all 3 duds are found at 48 h. The 1,000-impression guard binds first: at $5 a day and CPM $9 the average variant has about 560 impressions at 24 h and 1,100 at 48 h, so the first decisions arrive after roughly 44 hours. CTR is stored and shown but does not decide (the hook changes the first 3 seconds; clicks come from the identical call to action and are much noisier). The winner state can flip between evaluations (no hysteresis); a proposal for the same winner set is not repeated.

**Budget mover**: never moves money. `testing.evaluate` writes a `budget_move` approval ("N winners want $X more": each winner +`HOOKYARD_WINNER_BOOST_USD` a day, default $10; paused variants listed to go to $0, with the daily amount that frees). Only after the owner approves it does the engine call `change_budget` once per move (the adapter re-checks the approval, the test and the amount); in sandbox the call is recorded and `budget_moves.sandbox = true`. `approvals.executed_at` marks it done, so re-running changes nothing.

### The simulator

`platforms/simstats.py`: deterministic and seeded (`HOOKYARD_SIM_SEED`, default 1): hourly draws per variant, a few true winners (about 15%, 1.4x) and duds (about 15%, 0.65x), the rest within 6% of the field; spend follows the daily budget at CPM about $9 with noise. Used whenever sandbox is on. Every row it produces has `is_simulated = true` (`ad_tests.is_simulated`, `ad_stats.is_simulated`, and `budget_move` approval payloads carry `"simulated": true`), so the dashboard can label them. It is never used when sandbox is off.

## What the engine cannot do yet (honest list)

- No real account, so no real request has ever been made; every endpoint detail marked "from memory" may be off by a field name.
- The encrypted token store is not implemented: `platform_credentials` (migration 006) defines the columns, the only `credentials` implementation is `none`, and live runs end in `auth_expired` / `not_connected`.
- A video file must be readable through the storage plug-in; there is only a local-folder storage stub. The live path reads byte ranges through `file_loader`.
- Instagram video_url mode, TikTok PULL_FROM_URL, chunked Meta uploads, YouTube resume-from-offset and TikTok Ads are not built.
- The scheduler spreads posts but does not look at real engagement times; the window is a flat 09:00-21:00.
