"use client";

import { useState } from "react";
import { useStore } from "./store";
import { Header } from "./Header";
import { Logo } from "./Logo";
import type { ThemeChoice } from "@/lib/data/types";

export function SettingsForm() {
  const { settings, updateSettings, resetSettings, isDemo, remote, access, busy, actionError, saveSettings } = useStore();
  const [saved, setSaved] = useState(false);
  const locked = remote && !access.canWrite;
  const edit = (patch: Parameters<typeof updateSettings>[0]) => {
    setSaved(false);
    updateSettings(patch);
  };
  return (
    <>
      <Header />
      <main className="page-narrow" id="main">
        <p className="eyebrow">White-label</p>
        <h1>Settings</h1>
        <p className="note">
          Changes apply live across the app.{isDemo ? " Demo mode: saved in this browser only." : ""}{remote ? " Press Save to store them in the database for everyone who opens this Map." : ""}
        </p>
        {locked && (
          <p className="notice" role="note">
            Read-only. No owner passcode is set, so settings cannot be changed here.
          </p>
        )}
        <div className="settings-preview" aria-label="Preview">
          <Logo settings={settings} />
          <span className="btn btn-primary" aria-hidden="true">
            Accent
          </span>
          <span className="state state-working">
            <span className="dot" aria-hidden="true" />
            working
          </span>
        </div>
        <form
          className="form"
          onSubmit={async (e) => {
            e.preventDefault();
            if (!remote) return;
            const res = await saveSettings();
            setSaved(res.ok);
          }}
        >
          <div className="field">
            <label htmlFor="st-name">App name</label>
            <input id="st-name"
              disabled={locked} value={settings.appName} onChange={(e) => edit({ appName: e.target.value })} />
          </div>
          <div className="field-row">
            <div className="field">
              <label htmlFor="st-logo">Logo text</label>
              <input
                id="st-logo"
              disabled={locked}
                value={settings.logoText}
                onChange={(e) => edit({ logoText: e.target.value })}
              />
            </div>
            <div className="field field-sm">
              <label htmlFor="st-mark">Logo mark</label>
              <input
                id="st-mark"
              disabled={locked}
                maxLength={2}
                value={settings.logoMark}
                onChange={(e) => edit({ logoMark: e.target.value })}
              />
            </div>
          </div>
          <div className="field-row">
            <div className="field field-sm">
              <label htmlFor="st-accent">Accent colour</label>
              <input
                id="st-accent"
              disabled={locked}
                type="color"
                value={settings.accent}
                onChange={(e) => edit({ accent: e.target.value })}
              />
            </div>
            <div className="field">
              <label htmlFor="st-theme">Theme</label>
              <select
                id="st-theme"
              disabled={locked}
                value={settings.theme}
                onChange={(e) => edit({ theme: e.target.value as ThemeChoice })}
              >
                <option value="light">Light</option>
                <option value="dark">Dark</option>
                <option value="system">Match system</option>
              </select>
            </div>
          </div>
          <div className="field">
            <label htmlFor="st-tour-open">Tour opening line</label>
            <input
              id="st-tour-open"
              disabled={locked}
              maxLength={140}
              placeholder="Default: {agents} AI agents made {videosMade} short videos this week"
              value={settings.tourOpening ?? ""}
              onChange={(e) => edit({ tourOpening: e.target.value })}
            />
          </div>
          <div className="field">
            <label htmlFor="st-tour-close">Tour closing line</label>
            <input
              id="st-tour-close"
              disabled={locked}
              maxLength={140}
              placeholder="Default: Start with one brief. {appName} does the rest"
              value={settings.tourClosing ?? ""}
              onChange={(e) => edit({ tourClosing: e.target.value })}
            />
            <p className="help">Plain text, up to 140 characters. Tokens such as {"{appName}"} or {"{videosMade}"} are filled from real numbers. Empty keeps the default.</p>
          </div>
          {actionError && remote && (
            <p className="form-error" role="alert">
              {actionError}
            </p>
          )}
          {saved && remote && (
            <p className="note" role="status">
              Saved.
            </p>
          )}
          <div className="form-actions">
            {remote && (
              <button type="submit" className="btn btn-primary" disabled={locked || busy}>
                {busy ? "Saving..." : "Save"}
              </button>
            )}
            <button type="button" className="btn btn-ghost" disabled={locked} onClick={() => { setSaved(false); resetSettings(); }}>
              Reset to defaults
            </button>
          </div>
        </form>
      </main>
    </>
  );
}
