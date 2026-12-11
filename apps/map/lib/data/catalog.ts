import type { DepartmentId, InputKind, Platform, WhiteLabelSettings } from "./types";

/** Static labels only. No figures live here. */

export const DEPARTMENTS: {
  id: DepartmentId;
  name: string;
  blurb: string;
  roles: string[];
}[] = [
  {
    id: "trends",
    name: "Trend Research",
    blurb: "Finds formats, hooks and sounds that are rising now",
    roles: ["Trend scanner", "Hook miner", "Format spotter", "Ad library reader"],
  },
  {
    id: "scripts",
    name: "Scripts and Hooks",
    blurb: "Turns one brief into fifty checked hooks",
    roles: ["Hook writer", "Script writer", "Claims checker"],
  },
  {
    id: "creators",
    name: "AI Creators",
    blurb: "Gives each script a synthetic presenter you pick",
    roles: ["Avatar caster", "Set dresser", "Lip sync check"],
  },
  {
    id: "voice",
    name: "Voice",
    blurb: "Records the voiceover with timing",
    roles: ["Voice caster", "Read director", "Pacing check"],
  },
  {
    id: "edit",
    name: "Edit",
    blurb: "Cuts, captions and product shots. Music only if you upload it",
    roles: ["Cutter", "Caption burner", "B-roll picker", "Music matcher"],
  },
  {
    id: "variants",
    name: "Variants",
    blurb: "One video becomes twenty, each with a new first 3 s",
    roles: ["Hook swapper"],
  },
  {
    id: "publishing",
    name: "Publishing",
    blurb: "Queues videos for each platform within its limits",
    roles: ["Scheduler", "Ad uploader"],
  },
  {
    id: "testing",
    name: "Testing",
    blurb: "Finds winners and asks you before moving budget",
    roles: ["Hook tester", "Winner picker", "Budget mover"],
  },
];

export const DEPARTMENT_IDS = DEPARTMENTS.map((d) => d.id);

export function departmentName(id: DepartmentId): string {
  return DEPARTMENTS.find((d) => d.id === id)?.name ?? id;
}

export const INPUTS: { kind: InputKind; label: string }[] = [
  { kind: "brief", label: "Brand brief" },
  { kind: "product", label: "Product page" },
  { kind: "pastAds", label: "Past ads" },
  { kind: "trends", label: "Trends" },
  { kind: "reviews", label: "Reviews" },
  { kind: "voice", label: "Brand voice" },
  { kind: "library", label: "Video library" },
  { kind: "adAccount", label: "Ad account" },
];

export const PLATFORMS: { id: Platform; label: string }[] = [
  { id: "tiktok", label: "TikTok" },
  { id: "reels", label: "Reels" },
  { id: "shorts", label: "Shorts" },
];

export function platformLabel(p: Platform): string {
  return PLATFORMS.find((x) => x.id === p)?.label ?? p;
}

export const HOOK_LETTERS = "ABCDEFGHIJKLMNOPQRST".split("");

export const DEFAULT_SETTINGS: WhiteLabelSettings = {
  appName: "Hookyard",
  logoText: "Hookyard",
  logoMark: "H",
  accent: "#1f4fe0",
  theme: "light",
};
