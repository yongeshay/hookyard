"use client";

import { useRef, useState } from "react";
import { useStore } from "./store";
import { VideoArt } from "./Art";
import { safeMediaUrl } from "@/lib/media";
import { mediaFailureMessage, reportMediaFailure, useMediaFailed } from "./mediaFailures";
import { platformLabel } from "@/lib/data/catalog";
import type { VideoTile } from "@/lib/data/types";

/**
 * A video tile. With a media URL it plays a muted inline preview on hover or focus (first tap on touch screens);
 * a click (second tap) opens the full player sheet. Without one it shows the generated placeholder.
 */
export function VideoThumb({ v, size = "md", label }: { v: VideoTile; size?: "sm" | "md" | "lg"; label?: string }) {
  const { openVideo } = useStore();
  // Sanitised again in the browser: the URL is only ever used as a src attribute.
  const media = safeMediaUrl(v.mediaUrl);
  const dead = useMediaFailed(media);
  const [preview, setPreview] = useState(false);
  const touchFirst = useRef(false);
  const reduce = () => typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const start = () => {
    if (media && !dead && !reduce()) setPreview(true);
  };
  return (
    <button
      type="button"
      className={`vthumb vthumb-${size}${media ? " has-media" : ""}${dead ? " is-dead" : ""}`}
      onMouseEnter={start}
      onMouseLeave={() => setPreview(false)}
      onFocus={start}
      onBlur={() => setPreview(false)}
      onPointerDown={(e) => {
        touchFirst.current = e.pointerType === "touch" && Boolean(media) && !preview && !reduce();
      }}
      onClick={() => {
        if (touchFirst.current) {
          touchFirst.current = false;
          setPreview(true);
          return;
        }
        openVideo(v);
      }}
      aria-label={`Video ${label ?? v.id}, ${v.category}, ${v.platform ? `${platformLabel(v.platform)}, ` : ""}${media ? (dead ? mediaFailureMessage(media!) : "has a file") : "no rendered file yet"}. Open player`}
    >
      <VideoArt v={v} size={size} label={label} inButton />
      {media && preview && !dead && (
        <video
          className="vthumb-video"
          src={media}
          muted
          playsInline
          autoPlay
          loop
          preload="metadata"
          aria-hidden="true"
          onError={() => {
            reportMediaFailure(media);
            setPreview(false);
          }}
        />
      )}
      {media && dead && (
        <span className="vthumb-dead" title={mediaFailureMessage(media)}>
          preview unavailable
        </span>
      )}
      {media && !dead && (
        <span className="vthumb-play" aria-hidden="true">
          ▶
        </span>
      )}
    </button>
  );
}
