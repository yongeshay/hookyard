"use client";

import Link from "next/link";
import { useStore } from "./store";
import { Logo } from "./Logo";
import { SandboxWarning, sandboxSourceText } from "./SandboxWarning";

export function Header() {
  const { settings, profiles, activeId, setActiveId, snapshot, access, hasProfiles } = useStore();
  const waiting = snapshot.approvals.length;
  return (
    <>
    <header className="topbar">
      <div className="topbar-inner">
        <Link href="/" className="brand-link" aria-label={`${settings.appName} home`}>
          <Logo settings={settings} />
        </Link>
        {hasProfiles && snapshot.isDemo && (
          <span className="demo-badge" title="The rows behind this profile are sample data, flagged is_demo">
            DEMO DATA
          </span>
        )}
        {hasProfiles && snapshot.mode === "sandbox" && (
          <span className="sandbox-badge" title={sandboxSourceText(snapshot.sandboxState)}>
            SANDBOX
          </span>
        )}
        <div className="topbar-tools">
          {hasProfiles && (
            <label className="switcher">
              <span className="switcher-label">Brand profile</span>
              <select value={activeId} onChange={(e) => setActiveId(e.target.value)}>
                {profiles.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                    {p.isDemo ? " (demo)" : ""}
                  </option>
                ))}
              </select>
            </label>
          )}
          {access.canWrite && (
            <Link href="/profiles/new" className="btn btn-ghost">
              New profile
            </Link>
          )}
          {access.canWrite && (
            <Link href="/connect" className="btn btn-ghost">
              Connect
            </Link>
          )}
          <Link href="/approve" className={`btn ${waiting ? "btn-amber" : "btn-ghost"}`}>
            Approve{waiting ? <span className="count-pill">{waiting}</span> : null}
          </Link>
          <Link href="/settings" className="btn btn-ghost btn-icon" aria-label="Settings">
            <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
              <path
                fill="currentColor"
                d="M12 8.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7Zm8.6 4.6-1.7-.3a7 7 0 0 1-.7 1.7l1 1.4-1.4 1.4-1.4-1a7 7 0 0 1-1.7.7l-.3 1.7h-2l-.3-1.7a7 7 0 0 1-1.7-.7l-1.4 1-1.4-1.4 1-1.4a7 7 0 0 1-.7-1.7l-1.7-.3v-2l1.7-.3a7 7 0 0 1 .7-1.7l-1-1.4 1.4-1.4 1.4 1a7 7 0 0 1 1.7-.7l.3-1.7h2l.3 1.7a7 7 0 0 1 1.7.7l1.4-1 1.4 1.4-1 1.4a7 7 0 0 1 .7 1.7l1.7.3v2Z"
              />
            </svg>
          </Link>
          {access.gated && (
            <form method="post" action="/api/logout">
              <button type="submit" className="btn btn-ghost">
                Sign out
              </button>
            </form>
          )}
        </div>
      </div>
    </header>
    {hasProfiles && <SandboxWarning state={snapshot.sandboxState} />}
    </>
  );
}
