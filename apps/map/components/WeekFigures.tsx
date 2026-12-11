"use client";

import { Num } from "./Num";
import { Tag } from "./DataFlags";
import { formatInt, formatMoney, simulatedTag, spendLines } from "@/lib/data/derive";
import type { WeekStats } from "@/lib/data/types";

/**
 * The four headline figures. Each number that is simulated or sandbox-only carries its tag next to the number
 * itself: "simulated", "sandbox: not spent". Spend says per day, not a total.
 */
export function WeekFigures({ stats }: { stats: WeekStats }) {
  const testsTag = simulatedTag(stats.hooksTested, stats.hooksSimulated);
  const winnersTag = simulatedTag(stats.winners, stats.winnersSimulated);
  const spend = spendLines(stats.spend);
  return (
    <>
      <div className="stat">
        <dt>Videos made</dt>
        <dd>
          <Num value={stats.videosMade} />
        </dd>
        <dd className="stat-sub">
          <span className="num">{formatInt(stats.baseVideos)}</span> base + <span className="num">{formatInt(stats.variants)}</span> variants
        </dd>
      </div>
      <div className="stat">
        <dt>Hooks tested</dt>
        <dd>
          <Num value={stats.hooksTested} />
          {testsTag && <Tag title="Stats recorded by the engine's sandbox simulation, not from a live ad account">{testsTag}</Tag>}
        </dd>
      </div>
      <div className="stat">
        <dt>Winners</dt>
        <dd>
          <Num value={stats.winners} />
          {winnersTag && <Tag title="Picked from simulated stats, not from a live ad account">{winnersTag}</Tag>}
        </dd>
      </div>
      <div className="stat">
        <dt>Spend moved</dt>
        {spend.map((l) => (
          <dd key={l.text + (l.tag ?? "")} className={spend.length > 1 ? "stat-line" : undefined}>
            <Num value={l.amount} kind="money" />
            <span className="stat-unit">{l.text.replace(formatMoney(l.amount), "").trim()}</span>
            {l.tag && <Tag title="Recorded while sandbox was on: no money moved">{l.tag}</Tag>}
          </dd>
        ))}
      </div>
    </>
  );
}
