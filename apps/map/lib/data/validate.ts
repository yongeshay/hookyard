/** Server-side validation for writes. Throws DataError with a message the visitor can read. */
import { DataError } from "./db";
import type { NewProfileInput, WhiteLabelSettings } from "./types";

const THEMES = ["light", "dark", "system"];

export function cleanProfileInput(input: NewProfileInput): NewProfileInput {
  const str = (v: unknown, max: number, label: string): string => {
    const s = typeof v === "string" ? v.trim() : "";
    if (s.length > max) throw new DataError(`${label} is too long (max ${max} characters).`);
    return s;
  };
  const name = str(input?.name, 120, "Brand name");
  if (!name) throw new DataError("Give the brand a name.");
  const productUrl = str(input?.productUrl, 500, "Product page URL");
  if (productUrl && !/^https?:\/\/\S+$/i.test(productUrl)) throw new DataError("The product page URL should start with https://");
  const claimsIn = Array.isArray(input?.allowedClaims) ? input.allowedClaims : [];
  const allowedClaims = claimsIn.map((c) => (typeof c === "string" ? c.trim() : "")).filter(Boolean);
  if (allowedClaims.length > 60) throw new DataError("Too many allowed claims (max 60).");
  if (allowedClaims.some((c) => c.length > 300)) throw new DataError("An allowed claim is too long (max 300 characters).");
  return {
    name,
    product: str(input?.product, 200, "Product"),
    brief: str(input?.brief, 4000, "Brief"),
    productUrl,
    voiceNotes: str(input?.voiceNotes, 2000, "Brand voice notes"),
    allowedClaims: Array.from(new Set(allowedClaims)),
  };
}

export function cleanSettings(s: WhiteLabelSettings): WhiteLabelSettings {
  const appName = String(s?.appName ?? "").trim();
  const logoText = String(s?.logoText ?? "").trim();
  const logoMark = String(s?.logoMark ?? "").trim();
  if (!appName || appName.length > 60) throw new DataError("App name must be 1 to 60 characters.");
  if (!logoText || logoText.length > 60) throw new DataError("Logo text must be 1 to 60 characters.");
  if (!logoMark || [...logoMark].length > 2) throw new DataError("Logo mark must be 1 or 2 characters.");
  if (!/^#[0-9a-f]{6}$/i.test(String(s?.accent ?? ""))) throw new DataError("Accent must be a hex colour like #1f4fe0.");
  if (!THEMES.includes(s?.theme)) throw new DataError("Theme must be light, dark or system.");
  const out: WhiteLabelSettings = { appName, logoText, logoMark, accent: s.accent.toLowerCase(), theme: s.theme };
  for (const key of ["tourOpening", "tourClosing"] as const) {
    const v = String(s?.[key] ?? "").replace(/\s+/g, " ").trim();
    if (v.length > 140) throw new DataError("Tour captions must be 140 characters or fewer.");
    if (v) out[key] = v;
  }
  return out;
}

export function slugify(name: string): string {
  const s = name
    .normalize("NFKD")
    .replace(/[^\x00-\x7f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 40)
    .replace(/-+$/g, "");
  return s || "brand";
}

/** Database ids are bigints; refuse anything that is not a plain positive integer string. */
export function parseId(v: string, label = "id"): string {
  if (!/^[1-9][0-9]{0,17}$/.test(String(v))) throw new DataError(`Unknown ${label}.`);
  return String(v);
}
