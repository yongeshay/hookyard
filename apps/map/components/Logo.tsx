import type { WhiteLabelSettings } from "@/lib/data/types";

export function Logo({ settings }: { settings: WhiteLabelSettings }) {
  return (
    <span className="logo">
      <span className="logo-mark" aria-hidden="true">
        <span>{settings.logoMark.slice(0, 2)}</span>
      </span>
      <span className="logo-text">{settings.logoText || settings.appName}</span>
    </span>
  );
}
