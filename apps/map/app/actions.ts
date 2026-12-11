"use server";

/**
 * Writes. Server actions only: the database connection never reaches the browser.
 * Each action re-checks access itself (the proxy is the first line, this is the second).
 */
import { revalidatePath } from "next/cache";
import { getAccess } from "@/lib/access";
import { DataError, describeDbError } from "@/lib/data/db";
import { getDataProvider, providerKind } from "@/lib/data";
import type { BrandProfile, Decision, NewProfileInput, WhiteLabelSettings } from "@/lib/data/types";

export type ActionResult<T = undefined> = ({ ok: true } & (T extends undefined ? object : { value: T })) | { ok: false; error: string };

async function run<T>(fn: (p: ReturnType<typeof getDataProvider>) => Promise<T>): Promise<ActionResult<T>> {
  try {
    if (providerKind() !== "postgres") return { ok: false, error: "Saving to the database is only available when a database is connected." };
    const access = await getAccess();
    if (!access.canWrite) {
      return { ok: false, error: access.gated ? "Sign in first." : "This Map is read-only: the owner has not set a passcode." };
    }
    const value = await fn(getDataProvider());
    revalidatePath("/", "layout");
    return { ok: true, value } as ActionResult<T>;
  } catch (e) {
    if (e instanceof DataError) return { ok: false, error: e.message };
    console.error("[hookyard] action failed:", e instanceof Error ? `${e.name} ${(e as { code?: string }).code ?? ""}` : "unknown");
    const d = describeDbError(e);
    return { ok: false, error: d.hint ? `${d.message} ${d.hint}` : d.message };
  }
}

export async function createProfileAction(input: NewProfileInput): Promise<ActionResult<BrandProfile>> {
  return run((p) => p.createProfile(input));
}

export async function saveSettingsAction(settings: WhiteLabelSettings): Promise<ActionResult<WhiteLabelSettings>> {
  return run((p) => p.saveSettings(settings));
}

export async function decideApprovalAction(
  profileId: string,
  approvalId: string,
  decision: Decision | "pending",
): Promise<ActionResult<true>> {
  return run(async (p) => {
    await p.decideApproval(String(profileId), String(approvalId), decision);
    return true as const;
  });
}

/** "Start making videos": queues the pipeline's first job for a profile (owner only, database only). */
export async function startMakingAction(profileId: string): Promise<ActionResult<{ jobId: string; alreadyQueued: boolean }>> {
  return run(async (p) => {
    if (!p.startMaking) throw new DataError("Not supported.");
    return p.startMaking(String(profileId));
  });
}

export async function setPresenterPickedAction(profileId: string, presenterId: string, picked: boolean): Promise<ActionResult<true>> {
  return run(async (p) => {
    if (!p.setPresenterPicked) throw new DataError("Not supported.");
    await p.setPresenterPicked(String(profileId), String(presenterId), Boolean(picked));
    return true as const;
  });
}
