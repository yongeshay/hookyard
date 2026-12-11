# Hookyard: your Window 2 checklist

Everything here is done by you, by hand. Paste secrets yourself. Never send a password, key or code to the assistant. If a step lists no price, the docs list none.

## What is already done (do not redo)

- The whole build, in sandbox mode. Nothing posts and no ad money moves.
- The database is connected to the Vercel project and to GitHub (`DATABASE_URL` is set).
- Voice, script writing, editing and 20-variant making work. One test base video and one variant exist.

## Do first (unlocks the live site)

1. **Set the owner passcode.** Open https://vercel.com/shays-projects-2650810c/hookyard/settings/environment-variables . Add `HOOKYARD_OWNER_PASSCODE`, a long random value (16+ characters), for Production. Then Deployments, Redeploy. About 5 minutes. Free. Until you do, the live site is read-only and shows only the demo brand. After it, the site asks for the passcode at `/login`, and New profile, Settings and Approve work.
2. **Walk the site, then Approve the first batch.** The batch (3 test posts) waits on your Approve screen. In sandbox, approving only records what would happen.

## To make more and better videos

1. **Check Modal.** Open https://modal.com/settings. No card is on file, so there is no GPU. This cycle's free credit ($5) is used up, so presenter footage and video previews (they load from a Modal file link) do not work until the cycle resets or you add a card. The build's own cost count was too low; Modal's meter stopped at $5 while the build counted $1.56. Open Modal's usage page, find what used the credit, and set a spending limit. 15 minutes.
2. **Decide on a card.** A card raises the free credit to $30 a month and unlocks GPU. Modal can charge the card for anything used beyond the free credit, so set a spending limit in Modal first. It does not change the build's own $3 Modal stop or your `HOOKYARD_COST_CAP_USD` (default 0).
3. After adding a card, ask the assistant to run the GPU test. It measures real GPU speed.
4. **Stronger script writer (optional, paid).** Free Gemini quota limits script quality. A stronger model is a plug-in switch. To raise limits, turn on billing at https://aistudio.google.com/apikey . Price not stated in the docs.
5. **Live trend feeds.** Add as GitHub secrets at https://github.com/yongeshay/hookyard/settings/secrets/actions :
   - `YOUTUBE_API_KEY`: sign in at https://console.cloud.google.com/ , enable https://console.cloud.google.com/apis/library/youtube.googleapis.com , create a key at https://console.cloud.google.com/apis/credentials and limit it to "YouTube Data API v3". 15 minutes. Free.
   - `META_AD_LIBRARY_TOKEN`: first confirm identity at https://www.facebook.com/ID (can take days), make an app at https://developers.facebook.com/apps/ , make a token at https://developers.facebook.com/tools/explorer/ . It expires, so expect to refresh it. Ads outside the EU are mostly not returned, so `HOOKYARD_META_AD_COUNTRIES` defaults to `DE`.
   - Without these keys a built-in list of 40 trend formats is used. No TikTok or Instagram trend feed exists.
6. **Music.** It is off. Supply tracks you hold rights to and mark them as rights-confirmed for the brand. Cost depends on the licence.

## To post for real

1. **Set `HOOKYARD_TOKEN_KEY`** in Vercel, the same place as step 1 above. It must be 32 random bytes in base64 (Terminal: `openssl rand -base64 32`). Redeploy. Without it no platform account can be connected.
2. **Instagram:** switch the account to Business or Creator (Settings and privacy, Account type and tools). Make a Page at https://www.facebook.com/pages/create and link the account. Make a Meta app at https://developers.facebook.com/apps/ with Facebook Login for Business. Ask for `instagram_basic`, `instagram_content_publish`, `pages_read_engagement`. Public use needs App Review (https://developers.facebook.com/docs/app-review/ ; check this link is still right). Days, maybe business verification at https://business.facebook.com/settings/security .
3. **TikTok:** create the app at https://developers.tiktok.com/apps/ . Add Login Kit and Content Posting API, scope `video.publish`. Apply for the audit via https://developers.tiktok.com/doc/content-posting-api-get-started and https://developers.tiktok.com/doc/content-sharing-guidelines (check these links are still right). Days to weeks. Until it clears, keep the posting account private; posts show `needs_audit`.
4. **YouTube:** make a project at https://console.cloud.google.com/projectcreate , enable https://console.cloud.google.com/apis/library/youtube.googleapis.com , set up the consent screen (https://console.cloud.google.com/apis/credentials/consent ), publish it to production, and make a client at https://console.cloud.google.com/apis/credentials (scope `youtube.upload`). Then send the audit form: https://support.google.com/youtube/contact/yt_api_form (check this link is still right). Until it clears, uploads stay private.
5. **Connect each account** on the site's Connect page. Heads up: today that button is a placeholder and does nothing. The sign-in flow is a later build step.
6. **Make your first real brand** with New profile and pick its faces.
7. **Plan accounts.** Limit is 3 posts per account per day, so 62 videos a week need about 3 accounts per platform.

## To test ads for real

1. Make a business portfolio and ad account with a payment method: https://business.facebook.com/ and https://adsmanager.facebook.com/ .
2. Add the Marketing API product to your Meta app. Ask for `ads_management` and `ads_read` (https://developers.facebook.com/docs/marketing-api/overview/authorization ; check this link is still right).
3. Make a system user and long-lived token at https://business.facebook.com/settings/system-users . Assign the ad account and Page. Paste the token only on the Connect page.
4. **Set the money.** Real cost. The docs estimate about $200 per base video (20 variants, $5 a day each, 2 days). You choose how many variants get tested (`HOOKYARD_TEST_DAILY_USD`, `HOOKYARD_TEST_HOURS`, `HOOKYARD_WINNER_BOOST_USD`). A smaller budget makes the winner pick wait longer; it does not guess.

## Optional

1. TikTok Ads later: https://ads.tiktok.com/marketing_api/homepage (check this link is still right).
2. Scheduled runs (the engine check every 30 minutes, daily trends) are now on `main` and running on GitHub's free minutes.
3. **Last step: turn sandbox off** (`HOOKYARD_SANDBOX` to `0`). Only after one platform is connected and one approved post has been checked by hand.

## Capacity measured on CPU (GPU is unmeasured)

| Modal credit a month | Finished videos a week |
|---|---|
| $5 | about 9 |
| $30 | about 59 |

These are upper bounds. The plan's goal is 1,240 a week.

## What I cannot promise

- 1,000+ videos a week on free GPU.
- Public posting dates on TikTok and YouTube. Their audits decide.
- Reel-level avatar realism. Today it looks like a talking photo.
- That ads win. Testing measures; it does not guarantee.
