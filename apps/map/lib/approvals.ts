import { formatInt, formatMoney } from "./data/derive";
import { platformLabel } from "./data/catalog";
import type { Approval, MapSnapshot, Platform } from "./data/types";

const PER_DAY_UNITS = new Set(["per_day", "usd per day", "usd_per_day"]);

/** "Hook J" from a label that is "J" (demo) or already "Hook J" (engine variants). */
export const hookName = (variant: string): string => (/^hook\b/i.test(variant) ? variant : `Hook ${variant}`);

/** Human wording for an approval; every figure comes from the approval record. */
export function approvalTitle(a: Approval): string {
  switch (a.kind) {
    case "budget": {
      const n = a.testIds.length;
      return `${formatInt(n)} ${n === 1 ? "winner wants" : "winners want"} ${formatMoney(a.amount)} a day more ad spend`;
    }
    case "post": {
      if (a.organicPosts != null) return `${formatInt(a.organicPosts)} organic ${a.organicPosts === 1 ? "post" : "posts"} ready to go out`;
      return `${formatInt(a.videoCount)} ${a.videoCount === 1 ? "video" : "videos"} ready to post`;
    }
    case "ad_test": {
      const n = a.adTest?.variants ?? a.videoCount;
      return n > 0 ? `Start an ad test: ${formatInt(n)} ${n === 1 ? "variant" : "variants"}` : "Start an ad test";
    }
    case "claims": {
      const n = a.hookIds.length || (a.claimLines?.length ?? 0);
      return `${formatInt(n)} ${n === 1 ? "hook line needs" : "hook lines need"} your call on a claim`;
    }
  }
}

/** The ad test's money sentence. Never says more than the approval states. */
export function adTestSpendSentence(a: Approval, sandbox: boolean): string {
  const max = a.adTest?.maxTotalUsd ?? null;
  if (sandbox) {
    return "Sandbox: nothing is spent. This approval will not carry over to live mode; a live test needs a new approval.";
  }
  return max != null
    ? `Approving this allows up to ${formatMoney(max)} of ad spend.`
    : "This approval does not state a maximum spend: check the Testing view before you approve.";
}

/** Exactly what approving this card authorises, one plain sentence per effect. */
export function approvalAuthorises(a: Approval, s: MapSnapshot): string[] {
  const sandbox = s.mode === "sandbox";
  const out: string[] = [];
  switch (a.kind) {
    case "budget": {
      const n = a.testIds.length;
      const perDay = a.unit == null || PER_DAY_UNITS.has(a.unit);
      out.push(
        `Adds ${formatMoney(a.amount)}${perDay ? " a day" : ""} in total to the daily budget of ${formatInt(n)} winning ${n === 1 ? "ad" : "ads"}${n > 0 ? ` (${formatMoney(a.amount / n)}${perDay ? " a day" : ""} each)` : ""}.`,
      );
      if (!perDay) out.push(`The proposal's unit is "${a.unit}", not USD per day: check it before you approve.`);
      if (a.maxTotalUsd != null) out.push(`In total this can cost at most ${formatMoney(a.maxTotalUsd)} until the test ends.`);
      else out.push("This proposal does not state a maximum total.");
      if (a.pauses == null) out.push("This proposal does not list any ads to pause.");
      else if (a.pauses.length === 0) out.push("Pauses no ads.");
      else
        out.push(
          `Also pauses ${formatInt(a.pauses.length)} losing ${a.pauses.length === 1 ? "ad" : "ads"} (${a.pauses.map((p) => hookName(p.variant)).join(", ")})${
            a.freesPerDay ? `, which frees ${formatMoney(a.freesPerDay)} a day` : ""
          }.`,
        );
      out.push(sandbox ? "Sandbox: the move is recorded and nothing is spent." : "Live: the new budgets are sent to the ad account.");
      break;
    }
    case "post": {
      const by = a.platformCounts
        ? (Object.entries(a.platformCounts) as [Platform, number][])
            .filter(([, n]) => n > 0)
            .map(([p, n]) => `${platformLabel(p)} ${formatInt(n)}`)
            .join(", ")
        : "";
      const organic = a.organicPosts ?? Object.values(a.platformCounts ?? {}).reduce((n, x) => n + (x ?? 0), 0);
      out.push(`Releases ${formatInt(organic)} organic ${organic === 1 ? "post" : "posts"} to the posting queue, one variant per account${by ? ` (${by})` : ""}.`);
      out.push("Organic posts only: no ad is bought. A paid test is a separate approval.");
      out.push(sandbox ? "Sandbox: posts are recorded, not sent (sandbox: not posted)." : "Live: the posts go out on the connected accounts.");
      break;
    }
    case "ad_test": {
      const t = a.adTest;
      out.push(
        `Starts a paid test of ${t?.variants != null ? formatInt(t.variants) : "the"} ${t?.variants === 1 ? "variant" : "variants"}${t?.dailyUsdEach != null ? ` at ${formatMoney(t.dailyUsdEach)} a day each` : ""}${t?.hours != null ? ` for ${formatInt(t.hours)} hours` : ""}.`,
      );
      out.push(adTestSpendSentence(a, sandbox));
      break;
    }
    case "claims":
      out.push(
        `Records your decision on ${formatInt(a.hookIds.length || (a.claimLines?.length ?? 0))} flagged ${a.hookIds.length === 1 ? "line" : "lines"}: Approve lets the engine use exactly these lines, Not yet keeps them out. The Map rewrites and posts nothing.`,
      );
      break;
  }
  return out;
}

/**
 * The sandbox carry-over statement. The database stamps every approval with the sandbox state at the moment of the
 * decision (migration 008), so while sandbox is on the statement is a fact, not a hope.
 */
export function sandboxCarryNote(s: MapSnapshot, remote: boolean): string | null {
  if (s.mode !== "sandbox") return null;
  if (!remote) return "Demo: this decision is kept in this browser only.";
  return "Recorded as given in sandbox. It will never authorise a live post, ad test or budget change: if sandbox is turned off you will be asked again.";
}
