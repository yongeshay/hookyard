import { platformLabel } from "@/lib/data/catalog";
import type { Presenter, VideoTile } from "@/lib/data/types";

/** Generated placeholder for a vertical video: gradient, abstract presenter shape, id and category. */
export function VideoArt({
  v,
  size = "md",
  label,
  inButton = false,
}: {
  v: VideoTile;
  size?: "sm" | "md" | "lg";
  label?: string;
  /** Inside a button: render with spans (phrasing content) and leave the label to the button. */
  inButton?: boolean;
}) {
  const h = v.hue;
  if (inButton) {
    return (
      <span className={`vtile vtile-${size}`} style={{ background: `linear-gradient(165deg, hsl(${h} 62% 62%), hsl(${(h + 40) % 360} 58% 38%))` }}>
        <svg viewBox="0 0 90 160" className="vtile-shape" aria-hidden="true">
          <circle cx="45" cy="70" r="17" fill={`hsl(${(h + 200) % 360} 40% 92% / 0.55)`} />
          <path d="M14 160 C16 112, 74 112, 76 160 Z" fill={`hsl(${(h + 200) % 360} 40% 92% / 0.45)`} />
          <rect x="14" y="104" width="62" height="7" rx="3.5" fill="hsl(0 0% 100% / 0.75)" />
          <rect x="22" y="115" width="46" height="5" rx="2.5" fill="hsl(0 0% 100% / 0.5)" />
        </svg>
        <span className="vtile-id">{label ?? v.id}</span>
        <span className="vtile-cat">{v.category}</span>
      </span>
    );
  }
  return (
    <figure
      className={`vtile vtile-${size}`}
      style={{
        background: `linear-gradient(165deg, hsl(${h} 62% 62%), hsl(${(h + 40) % 360} 58% 38%))`,
      }}
      aria-label={`Video ${label ?? v.id}, ${v.category}${v.platform ? `, ${platformLabel(v.platform)}` : ""}`}
    >
      <svg viewBox="0 0 90 160" className="vtile-shape" aria-hidden="true">
        <circle cx="45" cy="70" r="17" fill={`hsl(${(h + 200) % 360} 40% 92% / 0.55)`} />
        <path d="M14 160 C16 112, 74 112, 76 160 Z" fill={`hsl(${(h + 200) % 360} 40% 92% / 0.45)`} />
        <rect x="14" y="104" width="62" height="7" rx="3.5" fill="hsl(0 0% 100% / 0.75)" />
        <rect x="22" y="115" width="46" height="5" rx="2.5" fill="hsl(0 0% 100% / 0.5)" />
      </svg>
      <span className="vtile-id">{label ?? v.id}</span>
      <figcaption className="vtile-cat">{v.category}</figcaption>
    </figure>
  );
}

/** Abstract synthetic presenter portrait (no photos, no likeness). */
export function Portrait({ p }: { p: Presenter }) {
  const h = p.hue;
  const id = `g-${p.id}`;
  return (
    <svg viewBox="0 0 100 100" className="portrait" aria-hidden="true">
      <defs>
        <linearGradient id={id} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor={`hsl(${h} 70% 78%)`} />
          <stop offset="1" stopColor={`hsl(${(h + 50) % 360} 55% 48%)`} />
        </linearGradient>
      </defs>
      <rect width="100" height="100" fill={`url(#${id})`} />
      <circle cx="50" cy="40" r="17" fill={`hsl(${(h + 180) % 360} 30% 96% / 0.85)`} />
      <path d="M18 100 C20 66, 80 66, 82 100 Z" fill={`hsl(${(h + 180) % 360} 30% 96% / 0.7)`} />
      <rect x="6" y="6" width="34" height="14" rx="3" fill="hsl(0 0% 0% / 0.28)" />
      <text x="23" y="16.5" textAnchor="middle" fontSize="9" fill="#fff" fontFamily="IBM Plex Mono, monospace">
        {p.initials}
      </text>
    </svg>
  );
}
