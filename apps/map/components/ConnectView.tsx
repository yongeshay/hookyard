"use client";

import { useState } from "react";
import { useStore } from "./store";
import { Header } from "./Header";
import { DataFlags } from "./DataFlags";
import { STATE_LABEL, connectCards } from "@/lib/connect";
import { formatDay } from "@/lib/format";
import type { ConnectProvider, PlatformAccount } from "@/lib/data/types";

export function ConnectView({
  accounts,
  tokenKey,
  ownerOnly,
  loadError,
}: {
  accounts: PlatformAccount[];
  tokenKey: boolean;
  ownerOnly: boolean;
  loadError: boolean;
}) {
  const { isDemo } = useStore();
  const [msg, setMsg] = useState<Partial<Record<ConnectProvider, string>>>({});
  const [busy, setBusy] = useState<ConnectProvider | null>(null);
  const cards = connectCards(accounts, tokenKey);

  async function connect(p: ConnectProvider) {
    setBusy(p);
    try {
      const res = await fetch(`/api/connect/${p}`, { method: "POST" });
      const body = (await res.json().catch(() => ({}))) as { message?: string; error?: string };
      setMsg((m) => ({ ...m, [p]: body.message ?? body.error ?? `Server answered ${res.status}.` }));
    } catch {
      setMsg((m) => ({ ...m, [p]: "Could not reach the server." }));
    } finally {
      setBusy(null);
    }
  }

  return (
    <>
      <Header />
      <main className="page-wide" id="main">
        <p className="eyebrow">Owner</p>
        <h1>Connect platforms</h1>
        {ownerOnly ? (
          <p className="notice" role="note">
            Owner only. Sign in as the owner to see and connect platform accounts.
          </p>
        ) : (
          <>
            <p className="note">
              One card per platform. Connecting opens the platform&apos;s own sign-in page; this app never asks for your
              password and never shows a token.
            </p>
            <p className="sandbox-note" role="note">
              <strong>PLACEHOLDER</strong> Connect is not switched on yet: the developer apps do not exist. The buttons
              below call a placeholder route that starts no sign-in and stores nothing.
            </p>
            <p className={`note ${tokenKey ? "t-good" : "t-waiting"}`}>
              Token encryption key (HOOKYARD_TOKEN_KEY): {tokenKey ? "set" : "not set, so no token can be stored"}.
            </p>
            {loadError && (
              <p className="form-error" role="alert">
                Could not read platform accounts from the database.
              </p>
            )}
            {isDemo && <p className="note">Demo mode: there is no database, so every platform shows as not connected.</p>}
            <ul className="connect-grid">
              {cards.map((c) => (
                <li key={c.provider} className={`connect-card cs-${c.state}`}>
                  <div className="connect-head">
                    <h2>{c.name}</h2>
                    <span className={`connect-state cs-pill-${c.state}`}>{STATE_LABEL[c.state]}</span>
                  </div>
                  <p className="connect-purpose">{c.purpose}</p>
                  {c.accounts.length > 0 && (
                    <ul className="connect-accounts">
                      {c.accounts.map((a) => (
                        <li key={a.id}>
                          {a.displayName || a.externalAccountId} · {STATE_LABEL[a.state]}
                          {a.expiresAt && <> · token until {formatDay(a.expiresAt)}</>} <DataFlags demo={a.isDemo} />
                        </li>
                      ))}
                    </ul>
                  )}
                  <p className="connect-next">
                    <strong>Next:</strong> {c.next}
                  </p>
                  <ol className="connect-steps">
                    {c.steps.map((s) => (
                      <li key={s.text}>
                        {s.text}
                        {s.url && (
                          <>
                            {" "}
                            <a href={s.url} target="_blank" rel="noopener noreferrer">
                              {s.url}
                            </a>
                          </>
                        )}
                      </li>
                    ))}
                  </ol>
                  <p className="connect-rule">{c.rule}</p>
                  <button type="button" className="btn btn-primary" onClick={() => connect(c.provider)} disabled={busy !== null}>
                    {busy === c.provider ? "Checking…" : `Connect ${c.name}`}
                  </button>
                  {msg[c.provider] && (
                    <p className="connect-msg" role="status">
                      {msg[c.provider]}
                    </p>
                  )}
                </li>
              ))}
            </ul>
          </>
        )}
      </main>
    </>
  );
}
