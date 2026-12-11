/** What the current visitor may do (server only). Reads the session cookie; never returns the passcode. */
import { cookies } from "next/headers";
import { SESSION_COOKIE, getPasscode, verifySession } from "./auth";
import { providerKind } from "./data";
import type { AccessInfo } from "./data/types";

export interface Access extends AccessInfo {
  /** Gate on and this visitor has no valid session. */
  locked: boolean;
}

export async function getAccess(env: Record<string, string | undefined> = process.env): Promise<Access> {
  const kind = providerKind(env);
  const passcode = getPasscode(env);
  if (!passcode) {
    return { gated: false, locked: false, readOnly: kind === "postgres", canWrite: kind === "demo" };
  }
  const token = (await cookies()).get(SESSION_COOKIE)?.value;
  const ok = await verifySession(passcode, token);
  return { gated: true, locked: !ok, readOnly: false, canWrite: ok };
}
