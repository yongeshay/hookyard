"use client";

import { useEffect, useRef } from "react";
import { useStore } from "./store";
import { VideoArt } from "./Art";
import { DataFlags } from "./DataFlags";
import { gateLabel, safeMediaUrl } from "@/lib/media";
import { platformLabel } from "@/lib/data/catalog";
import { mediaFailureMessage, reportMediaFailure, useMediaFailed } from "./mediaFailures";

/** Full player for one video: file (when there is one), script, hook letter, gate results, AI presenter flag. */
export function VideoSheet() {
  const { video, closeVideo, snapshot } = useStore();
  const dead = useMediaFailed(safeMediaUrl(video?.mediaUrl));
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!video) return;
    const last = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        closeVideo();
      }
    };
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("keydown", onKey, true);
      last?.focus?.();
    };
  }, [video, closeVideo]);

  if (!video) return null;
  const media = safeMediaUrl(video.mediaUrl);
  const hook = snapshot.hooks.find((h) => h.id === video.hookId);
  const gates = video.gates ?? [];
  const failed = gates.filter((g) => !g.ok);

  return (
    <div className="sheet-backdrop" onClick={closeVideo}>
      <div className="sheet" role="dialog" aria-modal="true" aria-labelledby="sheet-title" onClick={(e) => e.stopPropagation()}>
        <div className="sheet-player">
          {media && dead ? (
            <div className="sheet-dead" role="status">
              <VideoArt v={video} size="lg" />
              <p className="sheet-dead-msg">{mediaFailureMessage(media)}</p>
            </div>
          ) : media ? (
            <video className="sheet-video" src={media} controls playsInline preload="metadata" onError={() => reportMediaFailure(media)} />
          ) : (
            <VideoArt v={video} size="lg" />
          )}
        </div>
        <div className="sheet-info">
          <div className="sheet-head">
            <h2 id="sheet-title">
              <span className="num">{video.id}</span> · {video.hookLetter === "base" ? "Base video" : `Hook ${video.hookLetter}`}
            </h2>
            <button ref={closeRef} type="button" className="btn btn-ghost" onClick={closeVideo}>
              Close <span aria-hidden="true">✕</span>
            </button>
          </div>
          <p className="sheet-meta">
            Base <span className="num">{video.baseId}</span> · {video.category} · {video.hookLetter === "base" ? "the base file" : video.platform ? platformLabel(video.platform) : "ad test only"}{" "}
            <DataFlags demo={video.isDemo} simulated={video.isSimulated} />
          </p>
          {!media && (
            <p className="note">No rendered file for this video yet, so a generated placeholder is shown.</p>
          )}
          <dl className="sheet-facts">
            <div>
              <dt>Presenter</dt>
              <dd>
                {video.aiLabel === false ? (
                  "No AI label recorded"
                ) : (
                  <span className="ai-flag">AI-generated presenter (label burned in)</span>
                )}
              </dd>
            </div>
            <div>
              <dt>Quality gates</dt>
              <dd>
                {gates.length === 0 && video.gatesOk == null
                  ? "No gate results recorded"
                  : video.gatesOk === false || failed.length
                    ? <span className="t-waiting">{failed.length} of {gates.length} failed</span>
                    : <span className="t-good">passed{gates.length ? ` (${gates.length} of ${gates.length})` : ""}</span>}
              </dd>
            </div>
          </dl>
          {gates.length > 0 && (
            <ul className="gates">
              {gates.map((g) => (
                <li key={g.name} className={g.ok ? "gate-ok" : "gate-bad"}>
                  <span aria-hidden="true">{g.ok ? "✓" : "✕"}</span> {gateLabel(g.name)}
                  {g.value !== null && g.value !== undefined && <span className="num gate-val">{String(g.value)}</span>}
                </li>
              ))}
            </ul>
          )}
          {hook && video.hookLetter !== "base" && (
            <>
              <h3 className="mini-label">Hook {video.hookLetter}</h3>
              <p className="hook-text">{hook.text}</p>
            </>
          )}
          <h3 className="mini-label">Script</h3>
          <pre className="hook-script">{video.script || hook?.script || "No script recorded for this video."}</pre>
        </div>
      </div>
    </div>
  );
}
