/**
 * Connect page catalogue: one entry per platform, with what the owner must do next and the exact official URLs.
 * Platform names are text only (no third-party logos). The state of each card comes from platform_accounts rows.
 */
import type { ConnectProvider, ConnectState, PlatformAccount } from "./data/types";

export interface ConnectStep {
  text: string;
  url?: string;
}

export interface ConnectPlatform {
  provider: ConnectProvider;
  name: string;
  /** What this connection is for. */
  purpose: string;
  steps: ConnectStep[];
  /** Platform rule the owner should know before connecting. */
  rule: string;
}

export const CONNECT_PLATFORMS: ConnectPlatform[] = [
  {
    provider: "tiktok",
    name: "TikTok",
    purpose: "Posts approved videos through TikTok's Content Posting API.",
    steps: [
      { text: "Create a TikTok developer app (owner's TikTok for Developers account).", url: "https://developers.tiktok.com/doc/getting-started-create-an-app" },
      { text: "Add the Content Posting API product to the app.", url: "https://developers.tiktok.com/doc/content-posting-api-get-started" },
      { text: "Submit the app for audit; until it passes, posts from it are private only.", url: "https://developers.tiktok.com/doc/content-sharing-guidelines" },
    ],
    rule: "Unaudited apps can only post privately.",
  },
  {
    provider: "instagram",
    name: "Instagram Reels",
    purpose: "Publishes Reels to an Instagram professional (Business or Creator) account.",
    steps: [
      { text: "Create a Meta developer app.", url: "https://developers.facebook.com/apps/" },
      { text: "Set up Instagram content publishing for that app.", url: "https://developers.facebook.com/docs/instagram-platform/content-publishing/" },
    ],
    rule: "Needs a Business or Creator account; Meta limits API posts per account per 24 hours.",
  },
  {
    provider: "youtube",
    name: "YouTube Shorts",
    purpose: "Uploads Shorts with the YouTube Data API (videos.insert).",
    steps: [
      { text: "Enable the YouTube Data API v3 in a Google Cloud project.", url: "https://console.cloud.google.com/apis/library/youtube.googleapis.com" },
      { text: "Read the quota and compliance audit rules.", url: "https://developers.google.com/youtube/v3/guides/quota_and_compliance_audits" },
      { text: "Request the audit; until it passes, uploads stay private.", url: "https://support.google.com/youtube/contact/yt_api_form" },
    ],
    rule: "Uploads from an unaudited project are locked private.",
  },
  {
    provider: "meta_ads",
    name: "Meta Ads",
    purpose: "Runs the 48-hour hook tests and applies budget moves you approve.",
    steps: [
      { text: "Create a Meta developer app (or reuse the Instagram one).", url: "https://developers.facebook.com/apps/" },
      { text: "Add the Marketing API and get access to the ad account.", url: "https://developers.facebook.com/docs/marketing-api/get-started" },
    ],
    rule: "Budget moves still wait for your tap on Approve.",
  },
];

export const STATE_LABEL: Record<ConnectState, string> = {
  not_connected: "Not connected",
  connected: "Connected",
  needs_audit: "Needs audit",
  token_expired: "Token expired",
};

const RANK: Record<ConnectState, number> = { not_connected: 0, connected: 1, needs_audit: 2, token_expired: 3 };

export interface ConnectCard extends ConnectPlatform {
  state: ConnectState;
  accounts: PlatformAccount[];
  next: string;
}

/** One card per platform; the card's state is the most urgent state among its accounts. */
export function connectCards(accounts: PlatformAccount[], tokenKey: boolean): ConnectCard[] {
  return CONNECT_PLATFORMS.map((p) => {
    const mine = accounts.filter((a) => a.provider === p.provider);
    const state = mine.reduce<ConnectState>((acc, a) => (RANK[a.state] > RANK[acc] ? a.state : acc), mine.length ? "connected" : "not_connected");
    const next =
      state === "token_expired"
        ? "Sign in again on this page once Connect is live, to refresh the token."
        : state === "needs_audit"
          ? "Submit the platform's audit (see the steps). Until then posts stay private."
          : state === "connected"
            ? "Nothing to do."
            : !tokenKey
              ? "Create the developer app (steps below) and set HOOKYARD_TOKEN_KEY; then Connect can be switched on."
              : "Create the developer app (steps below); then Connect can be switched on.";
    return { ...p, state, accounts: mine, next };
  });
}

export function isConnectProvider(v: string): v is ConnectProvider {
  return CONNECT_PLATFORMS.some((p) => p.provider === v);
}
