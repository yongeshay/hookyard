"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useStore } from "./store";
import { formatDay, formatTime } from "@/lib/format";
import { startDisabledReason } from "@/lib/start";

/** "Start making videos" and the pipeline state below it (from jobs and agent_log). */
export function StartMaking() {
  const { snapshot, remote, access, startMaking, busy } = useStore();
  const router = useRouter();
  const [note, setNote] = useState<string | null>(null);
  const p = snapshot.profile;
  if (!p.hasBrandKit) return null;
  const reason = startDisabledReason({ remote, canWrite: access.canWrite, gated: access.gated, hasBrief: p.brief.trim().length > 0 });
  const st = snapshot.pipeline;
  const onClick = async () => {
    setNote(null);
    const res = await startMaking();
    if (res.ok) {
      setNote(res.alreadyQueued ? "Already requested today. The existing request is still in the queue." : "Saved. The engine picks it up next.");
      router.refresh();
    }
  };
  return (
    <div className="start-making">
      <button type="button" className="btn btn-primary" disabled={reason !== null || busy} onClick={onClick} aria-describedby="start-making-state">
        Start making videos
      </button>
      <p id="start-making-state" className="start-making-state" aria-live="polite">
        {reason ? (
          <span className="note">{reason}</span>
        ) : st ? (
          <>
            <span className={`pipe pipe-${st.kind}`}>{st.label}</span>
            {st.detail && <span className="note"> {st.detail}</span>}
            {st.at && (
              <span className="note">
                {" "}
                ({formatDay(st.at)} {formatTime(st.at)} UTC)
              </span>
            )}
          </>
        ) : null}
        {note && <span className="note"> {note}</span>}
      </p>
    </div>
  );
}
