"use client";

import { useEffect, useState } from "react";
import { useStore } from "./store";
import { sandboxSourceText } from "./SandboxWarning";
import { formatDay, formatTime } from "@/lib/format";

const NOT_MEASURED = "not measured yet";

function ago(iso: string, now: number): string {
  const s = Math.max(0, Math.round((now - Date.parse(iso)) / 1000));
  if (s < 90) return `${s} s ago`;
  const m = Math.round(s / 60);
  if (m < 90) return `${m} min ago`;
  const h = Math.round(m / 60);
  if (h < 36) return `${h} h ago`;
  return `${formatDay(iso)}`;
}

/** Always-visible engine status. Every value comes from rows; missing values say "not measured yet". */
export function StatusStrip() {
  const { system } = useStore();
  const [now, setNow] = useState<number | null>(null);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the clock starts after mount (no hydration mismatch)
    setNow(Date.now());
    const id = window.setInterval(() => setNow(Date.now()), 30_000);
    return () => window.clearInterval(id);
  }, []);
  const money = (n: number) => `$${n.toFixed(2)}`;
  const beat = system.lastHeartbeat;
  return (
    <aside className="status-strip" aria-label="Engine status">
      <span className={`ss-item ${system.sandbox ? "ss-sandbox" : "ss-live"}`} title={sandboxSourceText(system.sandboxState)}>
        <span className="ss-k">Sandbox</span> {system.sandbox ? "on" : "off"}{" "}
        <span className="ss-src">
          ({system.sandboxState.source === "database" ? "database setting" : system.sandboxState.source === "env" ? "HOOKYARD_SANDBOX, no database setting" : "demo"})
        </span>
        {system.sandboxState.disagree && <strong className="ss-warn"> · switches disagree</strong>}
      </span>
      <span className="ss-item">
        <span className="ss-k">GPU this month</span>{" "}
        {system.gpuSpendUsd === null ? NOT_MEASURED : `${money(system.gpuSpendUsd)} of ${money(system.costCapUsd)} cap`}
      </span>
      <span className="ss-item">
        <span className="ss-k">Queue</span>{" "}
        {system.queueDepth === null ? NOT_MEASURED : `${system.queueDepth} ${system.queueDepth === 1 ? "job" : "jobs"}`}
      </span>
      <span className="ss-item">
        <span className="ss-k">Last heartbeat</span>{" "}
        {beat ? (
          <>
            <time dateTime={beat.at} title={beat.at}>
              {now === null ? `${formatTime(beat.at)} UTC` : ago(beat.at, now)}
            </time>
            {" "}({beat.agent}{beat.isDemo ? ", demo row" : ""})
          </>
        ) : (
          NOT_MEASURED
        )}
      </span>
      <span className="ss-item">
        <span className="ss-k">Weekly capacity</span>{" "}
        {system.weeklyCapacity
          ? `${system.weeklyCapacity.videos.toLocaleString("en-US")} videos${system.weeklyCapacity.measuredAt ? `, measured ${formatDay(system.weeklyCapacity.measuredAt)}` : ""}`
          : NOT_MEASURED}
      </span>
    </aside>
  );
}
