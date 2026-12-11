/** Why the button is off, or null when the owner may press it. Exported for tests. */
export function startDisabledReason(args: { remote: boolean; canWrite: boolean; gated: boolean; hasBrief: boolean }): string | null {
  if (!args.remote) return "Demo data: no engine is connected to this Map, so nothing can be started.";
  if (!args.canWrite) return args.gated ? "Sign in as the owner to start the pipeline." : "Read-only: the owner has not set a passcode, so nothing can be started.";
  if (!args.hasBrief) return "The brand kit has no brief yet. Add one first.";
  return null;
}

