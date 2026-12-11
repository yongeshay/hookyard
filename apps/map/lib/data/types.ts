/**
 * Shared types for the Hookyard Map.
 *
 * Every figure the Map shows is derived from these records (see derive.ts).
 * Providers (demo, postgres) return these shapes; components never invent numbers.
 */

export type ProviderKind = "demo" | "postgres";
export type RunMode = "sandbox" | "live";

export type DepartmentId =
  | "trends"
  | "scripts"
  | "creators"
  | "voice"
  | "edit"
  | "variants"
  | "publishing"
  | "testing";

export type AgentState = "idle" | "working" | "waiting";

/** An input is connected only when the brand kit or a real source supplies it. "builtin" is the seed list, not live. */
export type InputState = "connected" | "builtin" | "missing";

export type InputKind =
  | "brief"
  | "product"
  | "pastAds"
  | "trends"
  | "reviews"
  | "voice"
  | "library"
  | "adAccount";

export type Platform = "tiktok" | "reels" | "shorts";
export type VideoStatus = "ready" | "queued" | "posted";
export type ClaimsStatus = "passed" | "flagged";
export type TestState = "winner" | "testing" | "paused";
export type TrendKind = "format" | "hook" | "sound" | "ad";
export type ApprovalKind = "budget" | "post" | "ad_test" | "claims";
export type Decision = "approved" | "snoozed";

/** Where the sandbox state shown on screen comes from. */
export interface SandboxInfo {
  /** The state the Map shows and words everything by: the database setting, else the environment variable. */
  on: boolean;
  source: "database" | "env" | "demo";
  /** The database setting `sandbox_state` (null when the row is missing). */
  dbOn: boolean | null;
  /** This site's own HOOKYARD_SANDBOX. */
  envOn: boolean;
  /** When the database switch was turned off (ISO), if it is off. */
  offSince: string | null;
  /** Both are known and say different things. */
  disagree: boolean;
}
export type ThemeChoice = "light" | "dark" | "system";

/** White-label settings: the app's own name, mark and accent. */
export interface WhiteLabelSettings {
  appName: string;
  logoText: string;
  /** One or two characters shown inside the logo tile. */
  logoMark: string;
  /** Hex colour, e.g. #1f4fe0. */
  accent: string;
  theme: ThemeChoice;
  /** Tour mode: replaces the opening caption when set (plain text, may use {tokens}; see lib/tour/captions.ts). */
  tourOpening?: string;
  /** Tour mode: replaces the closing call to action when set. */
  tourClosing?: string;
}

export interface BrandProfile {
  id: string;
  name: string;
  product: string;
  brief: string;
  productUrl: string;
  voiceNotes: string;
  allowedClaims: string[];
  /** State of each input for this profile (derived from the brand kit and real sources, never from outputs). */
  inputs: Record<InputKind, InputState>;
  /** Short note on where an input comes from, for the chip. */
  inputNotes?: Partial<Record<InputKind, string>>;
  /** IANA time zone of the profile's week (brand kit extra.timezone); UTC when absent or invalid. */
  timeZone?: string;
  /** The profile has a brand kit row (the "Start making videos" button needs one). */
  hasBrandKit?: boolean;
  createdAt: string;
  isDemo: boolean;
}

export interface Agent {
  id: string;
  departmentId: DepartmentId;
  role: string;
  /** Instance label, e.g. "Hook writer 03". */
  name: string;
  state: AgentState;
  isDemo: boolean;
}

export interface LogEntry {
  id: string;
  at: string;
  agentId: string;
  agentName: string;
  departmentId: DepartmentId;
  message: string;
  status: "done" | "waiting" | "running" | "failed";
  /** If set, this line waits on the approval with this id. */
  approvalId?: string;
  isDemo: boolean;
}

export interface Video {
  id: string;
  baseId: string;
  /** Hook letter A..T within its base video. */
  hookLetter: string;
  category: string;
  platform: Platform | null;
  status: VideoStatus;
  presenterId: string;
  hookId: string;
  createdAt: string;
  /** Seeded hue for the generated placeholder tile. */
  hue: number;
  isDemo: boolean;
}

/** One quality-gate result of the Edit department (videos.gates / variants.gates). */
export interface GateResult {
  name: string;
  ok: boolean;
  value?: string | number | null;
  limit?: string | number | null;
}

/** Compact projection of a video for tiles. */
export type VideoTile = Pick<
  Video,
  "id" | "baseId" | "hookLetter" | "category" | "status" | "hue" | "presenterId" | "hookId"
> & {
  /** Platform of the first organic post of this variant; null when it has none (ad-test only). */
  platform: Platform | null;
  /** Playable file (http or https only, already sanitised by lib/media.ts). Null or absent: placeholder tile. */
  mediaUrl?: string | null;
  /** The video carries the burned-in "AI-generated presenter" label. */
  aiLabel?: boolean;
  /** Overall gate verdict; null when the Edit department recorded none. */
  gatesOk?: boolean | null;
  gates?: GateResult[];
  /** Spoken script of the base video, when known. */
  script?: string | null;
  isDemo?: boolean;
  /** Row produced by a simulation (engine sandbox), not by a real platform. */
  isSimulated?: boolean;
};

export interface TrendItem {
  id: string;
  kind: TrendKind;
  title: string;
  evidence: string;
  /** Null when the source gave no number (for example seed-library rows). */
  metricLabel: string | null;
  metricValue: number | null;
  /** Week-over-week change, percent. Null when unknown. */
  change: number | null;
  sampleSize: number | null;
  /** Where the row came from, e.g. "seed", "youtube". */
  source?: string;
  /** Evidence link, already sanitised (plain http or https only); null when there is none. */
  evidenceUrl?: string | null;
  /** The row comes from the built-in seed list, not from a live source. */
  seed?: boolean;
  isDemo: boolean;
}

export interface Brief {
  id: string;
  title: string;
  summary: string;
  isDemo: boolean;
}

export interface Hook {
  id: string;
  briefId: string;
  index: number;
  angle: string;
  text: string;
  script: string;
  claimsStatus: ClaimsStatus;
  claimsNote: string;
  isDemo: boolean;
}

export interface Presenter {
  id: string;
  label: string;
  description: string;
  hue: number;
  initials: string;
  picked: boolean;
  isDemo: boolean;
}

export interface AdTest {
  id: string;
  videoId: string;
  hookId: string;
  platform: Platform;
  /** Share of viewers still watching at 3 s, 0..1. */
  hold3s: number;
  /** Click-through rate, 0..1. */
  ctr: number;
  budget: number;
  state: TestState;
  /** Extra budget the Budget mover proposes (winners only). */
  proposedIncrease: number;
  isDemo: boolean;
  /** Stats recorded by a simulation (sandbox), not read from a live ad account. */
  isSimulated?: boolean;
  /** The variant behind the test, for players and thumbnails (approve screen). */
  video?: VideoTile;
}

export interface BudgetMove {
  id: string;
  /** Daily budget added (unit says so), in USD. */
  amount: number;
  /** "usd per day" as the engine records it; null when the approval did not say. */
  unit: string | null;
  /** Recorded while sandbox was on: nothing was spent. */
  sandbox: boolean;
  at: string;
  status: "approved" | "pending";
  isDemo: boolean;
}

export interface AdTestTerms {
  variants: number | null;
  dailyUsdEach: number | null;
  totalDailyUsd: number | null;
  hours: number | null;
  maxTotalUsd: number | null;
}

export interface PausedAd {
  testId: string;
  variant: string;
  fromUsd: number;
}

export interface Approval {
  id: string;
  kind: ApprovalKind;
  departmentId: DepartmentId;
  createdAt: string;
  /** Agents that are waiting on this approval. */
  agentIds: string[];
  /** Ad tests whose budget increase this approval would apply (kind budget). */
  testIds: string[];
  /** Number of videos this approval would queue (kind post). */
  videoCount: number;
  /** Hooks needing a decision (kind claims). */
  hookIds: string[];
  amount: number;
  /** Budget: extra spend per day across the winners. Post: ad-test cap in total. */
  amountUnit?: "per_day" | "total";
  /** Budget: the losing ads this approval also pauses (null: the proposal does not list them). */
  pauses?: PausedAd[] | null;
  /** Budget: daily spend the pauses free up. */
  freesPerDay?: number | null;
  /** Budget: the unit the proposal states (payload.unit, "per_day"); null when it does not say. */
  unit?: string | null;
  /** Budget: most the move can spend in total until the test ends (payload.max_total_usd). */
  maxTotalUsd?: number | null;
  /** Budget: the engine's own sentence for the proposal (payload.summary). */
  summary?: string | null;
  /** Post: organic posts released, one variant per account. A post batch never starts an ad test. */
  organicPosts?: number | null;
  /** Ad test (kind ad_test): the paid test's terms, as the engine states them. */
  adTest?: AdTestTerms | null;
  /** Claims: the lines in question (payload.lines, aligned with hookIds) and why they wait. */
  claimLines?: string[];
  claimReason?: string | null;
  /** The approval was given while sandbox was on (database column given_in_sandbox, when present). */
  givenInSandbox?: boolean | null;
  /** Set when the owner answered "Not yet" (database providers; demo mode keeps this locally). */
  snoozed?: boolean;
  /** Videos per platform in this batch (kind post), counted from posts awaiting approval. */
  platformCounts?: Partial<Record<Platform, number>>;
  isDemo: boolean;
  isSimulated?: boolean;
}

/** Aggregated video counts, computed from Video records by countVideos(). */
export interface VideoCount {
  platform: Platform;
  status: VideoStatus;
  count: number;
}

export interface TestSummary {
  total: number;
  winners: number;
  testing: number;
  paused: number;
}

/**
 * Everything the Map needs for one profile. Aggregates in here are computed
 * from full record sets by the functions in derive.ts on the server.
 */
export interface MapSnapshot {
  provider: ProviderKind;
  mode: RunMode;
  isDemo: boolean;
  generatedAt: string;
  profile: BrandProfile;
  agents: Agent[];
  log: LogEntry[];
  videoCounts: VideoCount[];
  /** Most recent finished videos of this week, newest first. */
  recentVideos: VideoTile[];
  /** One base video and its hook variants (A..T). */
  variantSet: { base: VideoTile; variants: VideoTile[] } | null;
  /** This week's window, and the figures for it and for all time. */
  window: WeekWindow;
  week: PeriodFigures;
  allTime: PeriodFigures;
  /** Newest finished videos of all time (the "All time" view of the wall). */
  recentVideosAll: VideoTile[];
  /** Hours of the ad-test window as approved (approval payload) or configured; null when not recorded. */
  testHours: number | null;
  /** Voices cast per presenter and word-timing status. */
  voice: VoiceCast[];
  /** Engine pipeline state from jobs and agent_log; null when there is no engine (demo provider). */
  pipeline: PipelineState | null;
  /** The sandbox switch: database setting first, environment variable only when the setting is absent. */
  sandboxState: SandboxInfo;
  /** Posts held for the owner, by engine state (needs_audit, auth_expired, rejected). */
  postIssues?: Record<string, number>;
  trends: TrendItem[];
  brief: Brief | null;
  hooks: Hook[];
  presenters: Presenter[];
  testSummary: TestSummary;
  /** Top tests for the table (a subset of all tests). */
  testRows: AdTest[];
  /** Winner tests carrying a budget proposal (subset of all tests). */
  proposalTests: AdTest[];
  budgetMoves: BudgetMove[];
  approvals: Approval[];
  /** Recently approved approvals (database providers). */
  approved?: Approval[];
}

export interface InputStatus {
  kind: InputKind;
  label: string;
  state: InputState;
  connected: boolean;
  note: string | null;
}

export interface RoleSummary {
  role: string;
  count: number;
  state: AgentState;
}

export interface DepartmentSummary {
  id: DepartmentId;
  name: string;
  number: string;
  blurb: string;
  agentCount: number;
  roles: RoleSummary[];
  state: AgentState;
}

/** Monday-start week in the profile's time zone. `end` is exclusive. */
export interface WeekWindow {
  start: string;
  end: string;
  timeZone: string;
  firstDay: string;
  lastDay: string;
}

export interface SpendFigures {
  /** Approved outside sandbox, USD per day. */
  realPerDay: number;
  /** Approved in sandbox, USD per day: nothing was spent. */
  sandboxPerDay: number;
  /** Moves whose approval did not record the unit. */
  unitlessUsd: number;
  moves: number;
}

/** Figures for one period (this week, or all time). Every field is a count or sum over rows in that period. */
export interface PeriodFigures {
  baseVideos: number;
  variants: number;
  /** Finished videos before the newest base video's batch (the "from" side of the counter pill). */
  finishedBefore: number;
  adTests: number;
  adTestsSimulated: number;
  winners: number;
  winnersSimulated: number;
  spend: SpendFigures;
  /** Fewest and most variants any base video in the period has; null without base videos. */
  variantsPerBaseMin: number | null;
  variantsPerBaseMax: number | null;
  /** Base videos with music on (music is off unless the brand supplied a track). */
  musicOn: number;
}

export type StatsScope = "week" | "all";

export interface WeekStats {
  scope: StatsScope;
  /** Finished videos = base videos + variants (defined once, in derive.finishedVideos). */
  videosMade: number;
  baseVideos: number;
  variants: number;
  hooksTested: number;
  hooksSimulated: number;
  winners: number;
  winnersSimulated: number;
  spend: SpendFigures;
  /** Plain-text spend figure for captions, e.g. "$30 a day, sandbox: not spent". */
  spendMoved: number;
}

export type PipelineKind =
  | "not_started"
  | "queued"
  | "running"
  | "waiting_for_approval"
  | "waiting_for_gpu_budget"
  | "failed"
  | "done";

export interface PipelineState {
  kind: PipelineKind;
  label: string;
  detail: string | null;
  /** Department of the running stage, when known. */
  stage: DepartmentId | null;
  at: string | null;
}

export interface VoiceCast {
  presenterId: string;
  presenterName: string;
  voiceId: string | null;
  voiceGroup: string | null;
  tracks: number;
  /** Mean read length in seconds; null when unknown. */
  seconds: number | null;
  /** Tracks whose finished video carries caption word timings. */
  timed: number;
  isDemo: boolean;
}


export interface PlatformSummary {
  platform: Platform;
  label: string;
  ready: number;
  queued: number;
  posted: number;
  total: number;
}

export interface NewProfileInput {
  name: string;
  product: string;
  brief: string;
  productUrl: string;
  voiceNotes: string;
  allowedClaims: string[];
}

/** What the current visitor may do. */
export interface AccessInfo {
  /** An owner passcode is configured, so every page needs a session. */
  gated: boolean;
  /** Postgres provider without a passcode: nothing can be written and only demo profiles are shown. */
  readOnly: boolean;
  /** Writes (new profile, settings, approvals) are allowed for this visitor. */
  canWrite: boolean;
}

/** Engine health for the status strip. Null means "not measured yet": the strip never guesses. */
export interface SystemStatus {
  sandbox: boolean;
  /** Where `sandbox` comes from, and whether the database and this site's environment disagree. */
  sandboxState: SandboxInfo;
  /** HOOKYARD_COST_CAP_USD (default 0). */
  costCapUsd: number;
  /** Sum of GPU slot rows (avatar, voice, gpu) in cost_ledger this calendar month; null without rows. */
  gpuSpendUsd: number | null;
  /** Jobs queued or running; null when there is no job table to read (demo provider). */
  queueDepth: number | null;
  /** Newest agent_log line. */
  lastHeartbeat: { at: string; agent: string; isDemo: boolean } | null;
  /** True weekly capacity, when the engine has recorded one (settings key engine_weekly_capacity). */
  weeklyCapacity: { videos: number; measuredAt: string | null; note: string | null } | null;
}

export type ConnectProvider = "tiktok" | "instagram" | "youtube" | "meta_ads";
export type ConnectState = "not_connected" | "connected" | "needs_audit" | "token_expired";

/** A platform account row (platform_accounts, migration 007). Never carries the token itself. */
export interface PlatformAccount {
  id: string;
  provider: ConnectProvider;
  profileId: string | null;
  externalAccountId: string;
  displayName: string;
  state: ConnectState;
  scopes: string[];
  expiresAt: string | null;
  hasToken: boolean;
  isDemo: boolean;
}

/** Everything the app shell loads at start. */
export interface BootData {
  provider: ProviderKind;
  /** ok: normal; empty: reachable database with no profiles; error: database unreachable or broken. */
  status: "ok" | "empty" | "error";
  error?: { message: string; hint?: string };
  access: AccessInfo;
  settings: WhiteLabelSettings;
  profiles: BrandProfile[];
  snapshots: Record<string, MapSnapshot>;
  system: SystemStatus;
}

/** The data-access interface every provider implements. */
export interface DataProvider {
  readonly kind: ProviderKind;
  getSettings(): Promise<WhiteLabelSettings>;
  listProfiles(): Promise<BrandProfile[]>;
  getMapSnapshot(profileId: string): Promise<MapSnapshot>;
  createProfile(input: NewProfileInput): Promise<BrandProfile>;
  /** "pending" brings a "Not yet" approval back to the queue. */
  decideApproval(profileId: string, approvalId: string, decision: Decision | "pending"): Promise<void>;
  saveSettings(settings: WhiteLabelSettings): Promise<WhiteLabelSettings>;
  /** Optional: persist a picked presenter (database providers). */
  setPresenterPicked?(profileId: string, presenterId: string, picked: boolean): Promise<void>;
  /** Optional: engine health for the status strip. */
  getSystemStatus?(): Promise<SystemStatus>;
  /** Optional: queue the pipeline's first job for a profile (database providers). */
  startMaking?(profileId: string): Promise<{ jobId: string; alreadyQueued: boolean }>;
  /** Optional: connected platform accounts (database providers). */
  listPlatformAccounts?(): Promise<PlatformAccount[]>;
}
