"use client";

import { sandboxDisagreement } from "@/lib/data/sandbox";
import type { SandboxInfo } from "@/lib/data/types";

/** Tooltip text for the SANDBOX badge: says which switch it follows. */
export function sandboxSourceText(s: SandboxInfo): string {
  if (s.source === "database") return "Sandbox is on: nothing posts and no money is spent. Read from the database setting sandbox_state.";
  if (s.source === "env") return "Sandbox is on: nothing posts and no money is spent. This database has no sandbox_state setting yet, so this follows HOOKYARD_SANDBOX.";
  return "Sandbox is on: nothing posts and no money is spent.";
}

/** Shown only when the database setting and this site's HOOKYARD_SANDBOX say different things. */
export function SandboxWarning({ state }: { state: SandboxInfo }) {
  const text = sandboxDisagreement(state);
  if (!text) return null;
  return (
    <p className="banner banner-warn sandbox-warning" role="alert">
      <strong>Sandbox settings disagree.</strong> {text}
    </p>
  );
}
