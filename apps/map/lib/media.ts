/**
 * Media URLs come from database rows written by the engine (or, later, by people), so they are untrusted.
 * Only plain http(s) URLs pass; everything else becomes null and the generated placeholder tile is shown.
 * The result is only ever used as a `src` attribute, never as HTML.
 */
import type { GateResult } from "./data/types";

const MAX_URL = 2048;

export function safeMediaUrl(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const s = raw.trim();
  if (!s || s.length > MAX_URL) return null;
  // No whitespace, control characters, quotes or angle brackets anywhere (they never belong in a media URL).
  if (/[\s\u0000-\u001f\u007f"'<>\\`]/.test(s)) return null;
  if (!/^https?:\/\/[^/?#]/i.test(s)) return null;
  let u: URL;
  try {
    u = new URL(s);
  } catch {
    return null;
  }
  if (u.protocol !== "http:" && u.protocol !== "https:") return null;
  if (u.username || u.password) return null;
  if (!u.hostname) return null;
  return u.toString();
}

/**
 * The file endpoint of the Modal storage plug-in (gpu/app_storage.py): https://<workspace>--hookyard-files.modal.run/f/<token>.
 * When the GPU provider credit is used up those links stop answering, so a tile that fails to load says so.
 */
export function isModalFileUrl(url: string | null | undefined): boolean {
  if (!url) return false;
  try {
    const u = new URL(url);
    return u.hostname.endsWith(".modal.run") && u.pathname.startsWith("/f/");
  } catch {
    return false;
  }
}

export const MODAL_PREVIEW_MESSAGE = "Preview unavailable: GPU provider credit used up";
export const GENERIC_PREVIEW_MESSAGE = "Preview unavailable: the file did not load";

/** First safe URL among the candidates (e.g. meta.public_url, then storage_uri). */
export function firstSafeMediaUrl(...candidates: unknown[]): string | null {
  for (const c of candidates) {
    const u = safeMediaUrl(c);
    if (u) return u;
  }
  return null;
}

const GATE_LABELS: Record<string, string> = {
  file_ok: "File decodes",
  duration: "Duration",
  resolution: "1080x1920 at 30 fps",
  frame_rate: "Frame rate",
  audio_present: "Audio present",
  no_clipping: "No clipping",
  loudness: "Loudness",
  caption_coverage: "Caption coverage",
  captions_safe_area: "Captions in safe area",
  ai_label: "AI label present",
  file_size: "File size",
};

export function gateLabel(name: string): string {
  return GATE_LABELS[name] ?? name.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
}

const scalar = (v: unknown): string | number | null =>
  typeof v === "number" && Number.isFinite(v) ? v : typeof v === "string" ? v.slice(0, 80) : null;

/**
 * Engine gate report (engine/hookyard_engine/media/gates.py):
 * {"ok": bool, "failed": [...], "gates": {name: {ok, value, limit, note?}}}. Anything else gives [].
 */
export function parseGates(raw: unknown): GateResult[] {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return [];
  const gates = (raw as { gates?: unknown }).gates;
  if (!gates || typeof gates !== "object" || Array.isArray(gates)) return [];
  return Object.entries(gates as Record<string, unknown>)
    .filter(([, v]) => v && typeof v === "object")
    .slice(0, 40)
    .map(([name, v]) => {
      const g = v as Record<string, unknown>;
      return { name: name.slice(0, 60), ok: g.ok === true, value: scalar(g.value), limit: scalar(g.limit) };
    });
}

export function mediaFailureMessage(url: string): string {
  return isModalFileUrl(url) ? MODAL_PREVIEW_MESSAGE : GENERIC_PREVIEW_MESSAGE;
}
