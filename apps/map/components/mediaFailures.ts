"use client";

import { useSyncExternalStore } from "react";
import { mediaFailureMessage } from "@/lib/media";

export { mediaFailureMessage };

/** Media URLs that failed to load in this browser. Shared, so every tile of a dead file shows the same state. */
const failed = new Set<string>();
const listeners = new Set<() => void>();
let version = 0;

export function reportMediaFailure(url: string): void {
  if (failed.has(url)) return;
  failed.add(url);
  version++;
  listeners.forEach((l) => l());
}

/** True once a load of this URL has failed; then show mediaFailureMessage(url) instead of a player. */
export function useMediaFailed(url: string | null): boolean {
  const v = useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    () => version,
    () => 0,
  );
  void v;
  return url !== null && failed.has(url);
}

/** Tests only. */
export function resetMediaFailures(): void {
  failed.clear();
  version++;
}
