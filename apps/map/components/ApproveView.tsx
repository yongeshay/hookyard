"use client";

import Link from "next/link";
import { useStore } from "./store";
import { Logo } from "./Logo";
import { EmptyState } from "./EmptyState";
import { DataFlags, Tag } from "./DataFlags";
import { VideoThumb } from "./VideoThumb";
import { VideoSheet } from "./VideoSheet";
import { SandboxWarning, sandboxSourceText } from "./SandboxWarning";
import { splitApprovals } from "@/lib/approve-state";
import { approvalAuthorises, approvalTitle, hookName, sandboxCarryNote } from "@/lib/approvals";
import { platformLabel } from "@/lib/data/catalog";
import { formatInt, formatMoney, formatPct, platformSummaries } from "@/lib/data/derive";
import { formatTime } from "@/lib/format";
import type { Approval, MapSnapshot } from "@/lib/data/types";

const REVIEW_DEPT: Record<Approval["kind"], string> = {
  budget: "testing",
  post: "publishing",
  ad_test: "publishing",
  claims: "scripts",
};

function Detail({ a, s }: { a: Approval; s: MapSnapshot }) {
  if (a.kind === "budget") {
    const tests = s.proposalTests.filter((t) => a.testIds.includes(t.id));
    const pauseList = a.pauses && a.pauses.length > 0 ? (
      <ul className="ap-detail ap-pauses" aria-label="Ads this approval also pauses">
        {a.pauses.map((p) => (
          <li key={p.testId}>
            Pause {hookName(p.variant)}
            <span className="num ap-amt">-{formatMoney(p.fromUsd)} a day</span>
          </li>
        ))}
      </ul>
    ) : null;
    if (tests.length === 0) return <p className="note">The winning ads behind this proposal are not in the data any more.</p>;
    return (
      <>
      <ul className="ap-winners">
        {tests.map((t) => (
          <li key={t.id} className="ap-winner">
            {t.video ? <VideoThumb v={t.video} size="sm" label={t.video.hookLetter} /> : null}
            <div className="ap-winner-body">
              <p className="ap-winner-id">
                <span className="num">{t.videoId}</span> on {platformLabel(t.platform)}{" "}
                <DataFlags demo={t.isDemo} simulated={t.isSimulated} />
              </p>
              <dl className="ap-stats">
                <div>
                  <dt>3 s hold</dt>
                  <dd className="num">{formatPct(t.hold3s, 0)}</dd>
                </div>
                <div>
                  <dt>CTR</dt>
                  <dd className="num">{formatPct(t.ctr, 2)}</dd>
                </div>
                <div>
                  <dt>Budget</dt>
                  <dd className="num">{formatMoney(t.budget)} a day</dd>
                </div>
              </dl>
            </div>
            <span className="num ap-amt">+{formatMoney(t.proposedIncrease)} a day</span>
          </li>
        ))}
      </ul>
      {pauseList}
      {a.maxTotalUsd != null && (
        <p className="note ap-total">
          Most this move can spend in total: <span className="num">{formatMoney(a.maxTotalUsd)}</span> until the test ends.
        </p>
      )}
      </>
    );
  }
  if (a.kind === "post") {
    const rows = a.platformCounts
      ? platformSummaries(s.videoCounts).map((p) => ({ platform: p.platform, label: p.label, n: a.platformCounts?.[p.platform] ?? 0 }))
      : platformSummaries(s.videoCounts).map((p) => ({ platform: p.platform, label: p.label, n: p.ready }));
    const shown = rows.filter((r) => r.n > 0);
    return (
      <ul className="ap-detail">
        {shown.length === 0 && <li>No per-platform count recorded for this batch.</li>}
        {shown.map((p) => (
          <li key={p.platform}>
            {p.label}
            <span className="num ap-amt">
              {formatInt(p.n)} {p.n === 1 ? "post" : "posts"}
            </span>
          </li>
        ))}
      </ul>
    );
  }
  if (a.kind === "ad_test") {
    const t = a.adTest;
    const row = (label: string, value: string | null) => (value == null ? null : (
      <li key={label}>
        {label}
        <span className="num ap-amt">{value}</span>
      </li>
    ));
    return (
      <ul className="ap-detail ap-adtest" aria-label="Ad test terms">
        {row("Variants", t?.variants != null ? formatInt(t.variants) : null)}
        {row("Daily budget each", t?.dailyUsdEach != null ? `${formatMoney(t.dailyUsdEach)} a day` : null)}
        {row("All variants together", t?.totalDailyUsd != null ? `${formatMoney(t.totalDailyUsd)} a day` : null)}
        {row("Runs for", t?.hours != null ? `${formatInt(t.hours)} hours` : null)}
        {row("Most it can spend", t?.maxTotalUsd != null ? `${formatMoney(t.maxTotalUsd)} in total` : null)}
        {t == null && <li>The approval does not state the test&apos;s terms.</li>}
      </ul>
    );
  }
  // Claims review: the lines the engine wrote on the approval; older rows fall back to the hook rows.
  const byId = new Map(s.hooks.map((h) => [h.id, h]));
  const lines = a.claimLines && a.claimLines.length > 0
    ? a.claimLines.map((text, i) => ({ key: a.hookIds[i] ?? String(i), label: `Line ${i + 1}`, text }))
    : a.hookIds.map((id) => ({ key: id, label: `Hook ${byId.get(id)?.index ?? id}`, text: byId.get(id)?.text ?? byId.get(id)?.claimsNote ?? "" }));
  return (
    <>
      {a.claimReason && <p className="note ap-reason">{a.claimReason}</p>}
      <ul className="ap-detail ap-claim-lines" aria-label="Lines in question">
        {lines.length === 0 && <li>The approval does not carry the lines.</li>}
        {lines.map((l) => (
          <li key={l.key} className="ap-hook">
            <span className="num">{l.label}</span> {l.text ? <q>{l.text}</q> : null}
          </li>
        ))}
      </ul>
    </>
  );
}

/** Whether an approved row was given in sandbox (approvals.given_in_sandbox, stamped by the database). */
function GivenIn({ a, remote, demoSandbox }: { a: Approval; remote: boolean; demoSandbox: boolean }) {
  // null = decided before migration 008, or a browser-only demo decision: both count as sandbox.
  const sandbox = a.givenInSandbox ?? (remote ? true : demoSandbox);
  const unknown = a.givenInSandbox == null && remote;
  if (!sandbox) return <Tag title="Given while sandbox was off">given live</Tag>;
  return (
    <>
      <Tag title="Given while sandbox was on">{unknown ? "sandbox (before the record)" : "given in sandbox"}</Tag>
      <span className="ap-carry ap-carry-inline">Sandbox approvals never authorise live actions.</span>
    </>
  );
}

export function ApproveView() {
  const { hasProfiles } = useStore();
  return hasProfiles ? <ApproveBody /> : <EmptyState />;
}

function ApproveBody() {
  const { snapshot, rawSnapshot, decisions, decide, settings, isDemo, remote, profiles, activeId, setActiveId, access, actionError, optimistic, dismissFailed } =
    useStore();
  const split = splitApprovals(rawSnapshot.approvals, decisions, rawSnapshot.approved ?? []);
  // Money first (budget, ad test), then posting, then claims; newest first within a kind.
  const ORDER: Record<Approval["kind"], number> = { budget: 0, ad_test: 1, post: 2, claims: 3 };
  const pending = [...split.pending].sort((a, b) => ORDER[a.kind] - ORDER[b.kind] || b.createdAt.localeCompare(a.createdAt));
  const { snoozed, done } = split;
  const failed = Object.entries(optimistic).filter(([, e]) => e.status === "failed");
  const saving = (id: string) => optimistic[id]?.status === "saving";
  const locked = !access.canWrite;

  return (
    <div className="phone-page">
      <main className="phone" id="main">
        <header className="phone-head">
          <Link href="/" className="back-link">
            ← Map
          </Link>
          <Logo settings={settings} />
          {snapshot.isDemo && <span className="demo-badge">DEMO DATA</span>}
          {snapshot.mode === "sandbox" && <span className="sandbox-badge" title={sandboxSourceText(snapshot.sandboxState)}>SANDBOX</span>}
        </header>
        <SandboxWarning state={snapshot.sandboxState} />
        <label className="switcher switcher-block">
          <span className="switcher-label">Brand profile</span>
          <select value={activeId} onChange={(e) => setActiveId(e.target.value)}>
            {profiles.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </label>

        <h1 className="phone-title">
          Waits for you
          <span className="count-pill count-pill-lg">{pending.length}</span>
        </h1>
        <p className="note">Nothing posts and no budget moves without your tap.</p>
        {snapshot.mode === "sandbox" && (
          <p className="sandbox-note" role="note">
            <strong>SANDBOX</strong> Approving records the decision; nothing is posted or spent while sandbox is on, and these approvals do not carry over to live mode.
          </p>
        )}
        {snapshot.isDemo && (
          <p className="note">
            <DataFlags demo /> This brand is sample data: every number below is counted from demo records.
          </p>
        )}

        {access.readOnly && (
          <p className="notice" role="note">
            Read-only. No owner passcode is set, so approvals cannot be changed here.
          </p>
        )}
        {actionError && (
          <p className="form-error" role="alert">
            {actionError}
          </p>
        )}

        {failed.map(([id, e]) => {
          const a = rawSnapshot.approvals.find((x) => x.id === id);
          return (
            <p key={id} className="form-error" role="alert">
              Could not save {a ? `"${approvalTitle(a)}"` : "a decision"}: {e.error} It is back in the list.{" "}
              <button type="button" className="btn-link" onClick={() => dismissFailed(id)}>
                Dismiss
              </button>
            </p>
          );
        })}

        {pending.length === 0 && <p className="empty">All clear. Nothing is waiting for you.</p>}

        <ul className="ap-list">
          {pending.map((a) => (
            <li key={a.id} className={`ap-card ap-${a.kind}`}>
              <p className="ap-time num">
                {formatTime(a.createdAt)} UTC <DataFlags demo={a.isDemo} simulated={a.isSimulated} />
              </p>
              <h2 className="ap-title">{approvalTitle(a)}</h2>
              <Detail a={a} s={snapshot} />
              <div className="ap-auth">
                <p className="mini-label">Approving authorises</p>
                <ul>
                  {approvalAuthorises(a, snapshot).map((line) => (
                    <li key={line}>{line}</li>
                  ))}
                </ul>
                {sandboxCarryNote(snapshot, remote) && <p className="ap-carry">{sandboxCarryNote(snapshot, remote)}</p>}
              </div>
              <div className="ap-buttons">
                <button type="button" className="btn btn-primary" disabled={locked} onClick={() => decide(a.id, "approved")}>
                  Approve
                </button>
                <button type="button" className="btn btn-ghost" disabled={locked} onClick={() => decide(a.id, "snoozed")}>
                  Not yet
                </button>
                <Link href={`/#dept=${REVIEW_DEPT[a.kind]}`} className="btn btn-ghost">
                  Review
                </Link>
              </div>
            </li>
          ))}
        </ul>

        {snoozed.length > 0 && (
          <section className="ap-section">
            <h2 className="mini-label">Not yet · {snoozed.length}</h2>
            <ul className="ap-mini">
              {snoozed.map((a) => (
                <li key={a.id}>
                  <span>{approvalTitle(a)}</span>
                  {saving(a.id) && <span className="ap-saving">saving…</span>}
                  <button type="button" className="btn btn-ghost btn-sm" disabled={locked} onClick={() => decide(a.id, null)}>
                    Bring back
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}

        {done.length > 0 && (
          <section className="ap-section">
            <h2 className="mini-label">Approved · {done.length}</h2>
            <ul className="ap-mini">
              {done.map((a) => (
                <li key={a.id}>
                  <span className="t-good">✓</span> <span>{approvalTitle(a)}</span>
                  <GivenIn a={a} remote={remote} demoSandbox={snapshot.mode === "sandbox"} />
                  {saving(a.id) && <span className="ap-saving">saving…</span>}
                  {isDemo && (
                    <button type="button" className="btn btn-ghost btn-sm" onClick={() => decide(a.id, null)}>
                      Undo
                    </button>
                  )}
                </li>
              ))}
            </ul>
          </section>
        )}
      </main>
      <VideoSheet />
    </div>
  );
}
