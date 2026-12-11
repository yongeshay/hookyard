"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useStore } from "./store";
import { Num } from "./Num";
import { Portrait } from "./Art";
import { VideoThumb } from "./VideoThumb";
import { DataFlags, Tag } from "./DataFlags";
import { StatePill } from "./MapView";
import { DEPARTMENT_IDS, platformLabel } from "@/lib/data/catalog";
import {
  formatInt,
  formatMoney,
  formatPct,
  finishedVideos,
  platformSummaries,
  simulatedTag,
  summarizeDepartments,
} from "@/lib/data/derive";
import { formatWindow } from "@/lib/data/week";
import type { DepartmentId, Hook, MapSnapshot, TrendKind } from "@/lib/data/types";

export function DepartmentDetail() {
  const { openDept, closeDepartment, openDepartment, snapshot, tourActive } = useStore();
  const closeRef = useRef<HTMLButtonElement>(null);
  const lastFocus = useRef<HTMLElement | null>(null);
  const depts = useMemo(() => summarizeDepartments(snapshot.agents), [snapshot.agents]);

  useEffect(() => {
    // During the tour the tour controls keep the focus and handle Esc.
    if (!openDept || tourActive) return;
    lastFocus.current = (document.activeElement as HTMLElement) ?? null;
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") closeDepartment();
    };
    document.addEventListener("keydown", onKey);
    document.body.classList.add("no-scroll");
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.classList.remove("no-scroll");
      lastFocus.current?.focus?.();
    };
  }, [openDept, closeDepartment, tourActive]);

  if (!openDept) return null;
  const d = depts.find((x) => x.id === openDept)!;
  const idx = DEPARTMENT_IDS.indexOf(openDept);
  const prev = DEPARTMENT_IDS[(idx + DEPARTMENT_IDS.length - 1) % DEPARTMENT_IDS.length];
  const next = DEPARTMENT_IDS[(idx + 1) % DEPARTMENT_IDS.length];

  return (
    <div className={`drawer-backdrop${tourActive ? " drawer-tour" : ""}`} onClick={tourActive ? undefined : closeDepartment}>
      <div
        className="drawer"
        role="dialog"
        aria-modal={tourActive ? undefined : true}
        aria-labelledby="drawer-title"
        data-dept={openDept}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="drawer-head">
          <div className="drawer-title-row">
            <span className="dept-no">{d.number}</span>
            <h2 id="drawer-title">{d.name}</h2>
            <StatePill state={d.state} />
            {!tourActive && (
              <button ref={closeRef} type="button" className="btn btn-ghost drawer-close" onClick={closeDepartment}>
                Close <span aria-hidden="true">✕</span>
              </button>
            )}
          </div>
          <p className="drawer-blurb">{d.blurb}</p>
          <ul className="roster">
            {d.roles.map((r) => (
              <li key={r.role} className={`role role-${r.state}`}>
                <span className="dot" aria-hidden="true" />
                <span className="role-name">{r.role}</span>
                <span className="role-count">×{r.count}</span>
              </li>
            ))}
            <li className="roster-total">
              <Num value={d.agentCount} /> agents
            </li>
          </ul>
        </div>
        <div className="drawer-body">
          <DeptBody id={openDept} s={snapshot} />
        </div>
        {!tourActive && (
        <nav className="drawer-foot" aria-label="Departments">
          <button type="button" className="btn btn-ghost" onClick={() => openDepartment(prev)}>
            ← {depts.find((x) => x.id === prev)?.name}
          </button>
          <button type="button" className="btn btn-ghost" onClick={() => openDepartment(next)}>
            {depts.find((x) => x.id === next)?.name} →
          </button>
        </nav>
        )}
      </div>
    </div>
  );
}

function Empty({ children }: { children: React.ReactNode }) {
  return <p className="empty">{children}</p>;
}

function DeptBody({ id, s }: { id: DepartmentId; s: MapSnapshot }) {
  switch (id) {
    case "trends":
      return <Trends s={s} />;
    case "scripts":
      return <Scripts s={s} />;
    case "creators":
      return <Creators s={s} />;
    case "voice":
      return <Voice s={s} />;
    case "edit":
      return <Finished s={s} />;
    case "variants":
      return <Variants s={s} />;
    case "publishing":
      return <Publishing s={s} />;
    case "testing":
      return <Testing s={s} />;
  }
}

/* ---------- Trend Research ---------- */

const KIND_LABEL: Record<TrendKind, string> = {
  format: "Rising formats",
  hook: "Rising hooks",
  sound: "Rising sounds",
  ad: "Ads from ad libraries",
};

function Trends({ s }: { s: MapSnapshot }) {
  if (s.trends.length === 0) return <Empty>No trend signals yet. They appear after the first scan.</Empty>;
  const seedCount = s.trends.filter((t) => t.seed).length;
  const kinds: TrendKind[] = (["format", "hook", "sound", "ad"] as TrendKind[]).filter(
    (k) => k !== "ad" || s.trends.some((t) => t.kind === "ad"),
  );
  return (
    <>
      <p className="big-line">
        <Num value={s.trends.length} /> signals on file:{" "}
        {kinds.map((k, i) => (
          <span key={k}>
            <Num value={s.trends.filter((t) => t.kind === k).length} /> {k}s{i < kinds.length - 1 ? ", " : ""}
          </span>
        ))}
      </p>
      {seedCount > 0 && (
        <p className="note">
          {seedCount === s.trends.length ? "All of these" : `${formatInt(seedCount)} of these`} come from the built-in list (seed): hand-written formats and hooks, not live data, so they carry no view counts.
        </p>
      )}
      <div className="trend-cols">
        {kinds.map((k) => {
          const items = s.trends.filter((t) => t.kind === k);
          return (
            <section key={k} className="trend-col">
              <h3 className="mini-label">
                {KIND_LABEL[k]} · top {Math.min(5, items.length)} of {items.length}
              </h3>
              <ol className="trend-list">
                {items.slice(0, 5).map((t) => (
                  <li key={t.id} className="trend">
                    <span className="trend-title">{t.title}</span>
                    {t.metricValue !== null && (
                      <span className="trend-metric">
                        <span className="num">{formatInt(t.metricValue)}</span> {t.metricLabel}
                        {t.change !== null && <span className="trend-change num">+{t.change}%</span>}
                      </span>
                    )}
                    <span className="trend-evidence">
                      {t.seed && <span className="flag flag-demo tag-inline">seed</span>} {t.evidence}
                      {t.evidenceUrl && (
                        <>
                          {" "}
                          <a href={t.evidenceUrl} target="_blank" rel="noopener noreferrer" className="trend-link">
                            evidence link
                          </a>
                        </>
                      )}
                    </span>
                  </li>
                ))}
              </ol>
            </section>
          );
        })}
      </div>
    </>
  );
}

/* ---------- Scripts and Hooks ---------- */

function Scripts({ s }: { s: MapSnapshot }) {
  const [sel, setSel] = useState<Hook | null>(s.hooks[0] ?? null);
  if (!s.brief || s.hooks.length === 0) return <Empty>No brief yet. Add a brand brief to the profile to get hooks.</Empty>;
  const n = s.hooks.length;
  const flagged = s.hooks.filter((h) => h.claimsStatus === "flagged").length;
  const current = sel ? (s.hooks.find((h) => h.id === sel.id) ?? sel) : null;
  return (
    <>
      <p className="big-line">
        1 brief, <Num value={n} /> hooks · <Num value={n - flagged} /> passed the claims check
        {flagged > 0 && (
          <>
            , <span className="t-waiting"><Num value={flagged} /> flagged</span>
          </>
        )}
      </p>
      <div className="fan-wrap">
        <div className="fan" role="group" aria-label={`${n} hooks fanned out from one brief`}>
          <div className="fan-brief">
            <span className="mini-label">Brief</span>
            <strong>{s.brief.title}</strong>
          </div>
          {s.hooks.map((h, i) => {
            const ring = i < 22 ? 0 : 1;
            const inRing = ring === 0 ? 22 : n - 22;
            const k = ring === 0 ? i : i - 22;
            const angle = Math.PI * (inRing === 1 ? 0.5 : k / (inRing - 1));
            const r = ring === 0 ? 34 : 46;
            const x = 50 - Math.cos(angle) * r;
            const y = 96 - Math.sin(angle) * r * 1.75;
            return (
              <button
                key={h.id}
                type="button"
                className={`fan-node claims-${h.claimsStatus} ${current?.id === h.id ? "is-sel" : ""}`}
                style={{ left: `${x}%`, top: `${y}%` }}
                onClick={() => setSel(h)}
                aria-pressed={current?.id === h.id}
                aria-label={`Hook ${h.index}: ${h.angle}, claims ${h.claimsStatus}`}
              >
                {h.index}
              </button>
            );
          })}
        </div>
      </div>
      {current && (
        <article className={`hook-card claims-${current.claimsStatus}`} aria-live="polite">
          <header>
            <span className="mono-tag">Hook {current.index}</span>
            <span className="mono-tag">{current.angle}</span>
            <span className={`claims-tag claims-${current.claimsStatus}`}>
              claims check: {current.claimsStatus === "passed" ? "passed" : "flagged"}
            </span>
          </header>
          <p className="hook-text">{current.text}</p>
          <pre className="hook-script">{current.script}</pre>
          <p className="hook-note">{current.claimsNote}</p>
        </article>
      )}
      <ul className="hook-list">
        {s.hooks.slice(0, 50).map((h) => (
          <li key={h.id}>
            <button type="button" className={`hook-row claims-${h.claimsStatus}`} onClick={() => setSel(h)}>
              <span className="num">{String(h.index).padStart(2, "0")}</span>
              <span className="hook-row-angle">{h.angle}</span>
              <span className="hook-row-text">{h.text}</span>
              <span className={`claims-tag claims-${h.claimsStatus}`}>{h.claimsStatus}</span>
            </button>
          </li>
        ))}
      </ul>
    </>
  );
}

/* ---------- AI Creators ---------- */

function Creators({ s }: { s: MapSnapshot }) {
  const { togglePresenter } = useStore();
  const [all, setAll] = useState(false);
  if (s.presenters.length === 0) return <Empty>No presenters yet for this profile.</Empty>;
  const picked = s.presenters.filter((p) => p.picked).length;
  const shown = all ? s.presenters : s.presenters.slice(0, 20);
  return (
    <>
      <p className="big-line">
        <Num value={s.presenters.length} /> AI presenters, <Num value={shown.length} /> shown ·{" "}
        <span className="t-accent">
          <Num value={picked} /> picked by you
        </span>
      </p>
      <p className="note">All presenters are synthetic placeholders. No real person&apos;s likeness is used.</p>
      <ul className="presenters">
        {shown.map((p) => (
          <li key={p.id}>
            <button
              type="button"
              className={`presenter ${p.picked ? "is-picked" : ""}`}
              aria-pressed={p.picked}
              onClick={() => togglePresenter(p.id)}
            >
              <Portrait p={p} />
              <span className="presenter-label">
                {p.label}
                <span className="presenter-pick">{p.picked ? "✓ picked" : "pick"}</span>
              </span>
              <span className="presenter-desc">{p.description}</span>
            </button>
          </li>
        ))}
      </ul>
      {s.presenters.length > 20 && (
        <button type="button" className="btn btn-ghost" onClick={() => setAll((x) => !x)}>
          {all ? "Show 20" : `Show all ${s.presenters.length}`}
        </button>
      )}
    </>
  );
}

/* ---------- Voice + Edit ---------- */

function Finished({ s }: { s: MapSnapshot }) {
  const { tourActive, scope } = useStore();
  const f = scope === "week" ? s.week : s.allTime;
  const total = finishedVideos(f);
  const wall = scope === "week" ? s.recentVideos : s.recentVideosAll;
  const period = scope === "week" ? "this week" : "all time";
  if (total === 0) return <Empty>{scope === "week" ? "No finished videos this week." : "No finished videos yet."}</Empty>;
  const before = Math.min(total, f.finishedBefore);
  const rows = [0, 1].map((r) => wall.filter((_, i) => i % 2 === r));
  const per =
    f.variantsPerBaseMin === null
      ? null
      : f.variantsPerBaseMin === f.variantsPerBaseMax
        ? `each finished in ${formatInt(f.variantsPerBaseMin)} hook ${f.variantsPerBaseMin === 1 ? "version" : "versions"}`
        : `with ${formatInt(f.variantsPerBaseMin)} to ${formatInt(f.variantsPerBaseMax ?? 0)} hook versions each`;
  const music =
    f.musicOn === 0
      ? "Music is off: no track is added unless the brand uploads and confirms one."
      : `Music is on for ${formatInt(f.musicOn)} of ${formatInt(f.baseVideos)} base videos (tracks the brand supplied).`;
  return (
    <>
      <p className="big-line">
        <span className="pill-count">
          {before < total && (
            <>
              <span className="num pill-from">{formatInt(before)}</span> <span aria-hidden="true">→</span>{" "}
            </>
          )}
          <Num value={total} from={before} /> videos {period}
        </span>
      </p>
      <p className="note">
        {scope === "week" ? `Week of ${formatWindow(s.window)}. ` : ""}Finished videos = base videos + variants:{" "}
        <span className="num">{formatInt(f.baseVideos)}</span> base + <span className="num">{formatInt(f.variants)}</span> variants.
      </p>
      {before < total && (
        <p className="note">
          <span className="num">{formatInt(before)}</span> before the newest batch, <span className="num">{formatInt(total)}</span> now.
        </p>
      )}
      <p className="note">
        Voice records each script, then Edit cuts, burns captions and adds product shots. {music}{" "}
        <span className="num">{formatInt(f.baseVideos)}</span> base {f.baseVideos === 1 ? "video" : "videos"} {period}
        {per ? `, ${per}` : ""}.
      </p>
      <h3 className="mini-label">Recently finished · {wall.length} newest</h3>
      <div className={`clip-rows${tourActive ? " is-touring" : ""}`} tabIndex={0} aria-label="Recently finished videos, scroll sideways">
        {rows.map((row, ri) => (
          <div key={ri} className={`clip-row clip-row-${ri}`}>
            {row.map((v) => (
              <VideoThumb key={v.id} v={v} size="md" />
            ))}
            {tourActive &&
              row.map((v) => (
                <span key={`dup-${v.id}`} className="clip-dup" aria-hidden="true">
                  <VideoThumb v={v} size="md" />
                </span>
              ))}
          </div>
        ))}
      </div>
    </>
  );
}

/* ---------- Voice ---------- */

function Voice({ s }: { s: MapSnapshot }) {
  const tracks = s.voice.reduce((n, v) => n + v.tracks, 0);
  const timed = s.voice.reduce((n, v) => n + v.timed, 0);
  if (s.voice.length === 0) return <Empty>No voice tracks yet. The Voice caster records one per script.</Empty>;
  return (
    <>
      <p className="big-line">
        <Num value={tracks} /> voice {tracks === 1 ? "track" : "tracks"} · <Num value={s.voice.length} /> {s.voice.length === 1 ? "voice" : "voices"} cast
      </p>
      <p className="note">
        The same presenter always gets the same voice. Word timing: <span className="num">{formatInt(timed)}</span> of{" "}
        <span className="num">{formatInt(tracks)}</span> tracks have caption word timings on their finished video; the rest are waiting for Edit.
      </p>
      <table className="table">
        <caption className="mini-label">Voice cast per presenter</caption>
        <thead>
          <tr>
            <th scope="col">Presenter</th>
            <th scope="col">Voice</th>
            <th scope="col">Tracks</th>
            <th scope="col">Mean read</th>
            <th scope="col">Word timings</th>
          </tr>
        </thead>
        <tbody>
          {s.voice.map((v) => (
            <tr key={`${v.presenterId}-${v.voiceId}`}>
              <th scope="row">
                {v.presenterName} <DataFlags demo={v.isDemo} />
              </th>
              <td>
                {v.voiceId ?? "not recorded"}
                {v.voiceGroup ? ` (${v.voiceGroup})` : ""}
              </td>
              <td className="num">{formatInt(v.tracks)}</td>
              <td className="num">{v.seconds === null ? "n/a" : `${v.seconds.toFixed(1)} s`}</td>
              <td>
                {v.timed >= v.tracks && v.tracks > 0 ? (
                  <span className="t-good">timed</span>
                ) : v.timed > 0 ? (
                  <span className="t-waiting">
                    {formatInt(v.timed)} of {formatInt(v.tracks)} timed
                  </span>
                ) : (
                  <span className="t-waiting">not timed yet</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

/* ---------- Variants ---------- */

function Variants({ s }: { s: MapSnapshot }) {
  if (!s.variantSet) return <Empty>No variants yet.</Empty>;
  const { base, variants } = s.variantSet;
  const hookText = (id: string) => s.hooks.find((h) => h.id === id)?.text ?? "";
  return (
    <>
      <p className="big-line">
        1 video, <Num value={variants.length} /> hooks · each version gets a different first 3 seconds
      </p>
      <div className="variants">
        <div className="variants-base">
          <VideoThumb v={base} size="lg" label={base.id} />
          <p className="note">
            Base <span className="num">{base.id}</span>, {base.category}
          </p>
        </div>
        <ol className="variants-grid">
          {variants.map((v) => (
            <li key={v.id} className="variant">
              <VideoThumb v={v} size="sm" label={`Hook ${v.hookLetter}`} />
              <span className="variant-id num">{v.id}</span>
              <span className="variant-hook" title={hookText(v.hookId)}>
                {hookText(v.hookId)}
              </span>
            </li>
          ))}
        </ol>
      </div>
    </>
  );
}

/* ---------- Publishing ---------- */

const ISSUE_LABEL: Record<string, string> = {
  needs_audit: "need the platform audit",
  auth_expired: "need you to sign in again",
  rejected: "rejected by the platform",
};

function Publishing({ s }: { s: MapSnapshot }) {
  const rows = platformSummaries(s.videoCounts);
  const total = rows.reduce((n, r) => n + r.total, 0);
  const max = Math.max(1, ...rows.map((r) => r.total));
  const sum = (k: "ready" | "queued" | "posted") => rows.reduce((n, r) => n + r[k], 0);
  return (
    <>
      {s.mode === "sandbox" && (
        <p className="banner banner-amber">Sandbox mode: every queued post is a record only (sandbox: not posted). One organic post per account per base video; the 20 variants go to ad tests.</p>
      )}
      <ul className="platforms">
        {rows.map((r) => (
          <li key={r.platform} className="platform">
            <span className="platform-name">{r.label}</span>
            {s.mode === "sandbox" ? (
              <span className="platform-big">
                <Num value={r.queued} /> <span className="platform-big-label">queued</span> <Tag title="Sandbox is on: the engine records these posts and sends nothing">sandbox: not posted</Tag>
              </span>
            ) : (
              <span className="platform-big">
                <Num value={r.posted} /> <span className="platform-big-label">posted</span>
              </span>
            )}
            <span className="bar" aria-hidden="true">
              <span className="bar-p" style={{ width: `${(r.posted / max) * 100}%` }} />
              <span className="bar-q" style={{ width: `${(r.queued / max) * 100}%` }} />
              <span className="bar-r" style={{ width: `${(r.ready / max) * 100}%` }} />
            </span>
            <span className="platform-meta">
              <span className="t-good">
                <Num value={r.posted} /> posted
              </span>
              {s.mode !== "sandbox" && (
                <span className="t-accent">
                  {" · "}
                  <Num value={r.queued} /> queued
                </span>
              )}
              {r.ready > 0 && (
                <span className="t-waiting">
                  {" · "}
                  <Num value={r.ready} /> waiting for you
                </span>
              )}
            </span>
          </li>
        ))}
      </ul>
      {s.postIssues && (
        <p className="banner banner-amber">
          Held for you:{" "}
          {Object.entries(s.postIssues)
            .map(([k, n]) => `${formatInt(n)} ${ISSUE_LABEL[k] ?? k.replace(/_/g, " ")}`)
            .join(", ")}
          .
        </p>
      )}
      <table className="table">
        <caption className="mini-label">Organic posts per platform (all time)</caption>
        <thead>
          <tr>
            <th scope="col">Platform</th>
            <th scope="col">Waiting for you</th>
            <th scope="col">Queued</th>
            <th scope="col">Posted</th>
            <th scope="col">Total</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.platform}>
              <th scope="row">{r.label}</th>
              <td className="num">{formatInt(r.ready)}</td>
              <td className="num">{formatInt(r.queued)}</td>
              <td className="num">{formatInt(r.posted)}</td>
              <td className="num">{formatInt(r.total)}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr>
            <th scope="row">All posts so far</th>
            <td className="num">{formatInt(sum("ready"))}</td>
            <td className="num">{formatInt(sum("queued"))}</td>
            <td className="num">{formatInt(sum("posted"))}</td>
            <td className="num">{formatInt(total)}</td>
          </tr>
        </tfoot>
      </table>
      {sum("ready") > 0 && (
        <Link href="/approve" className="btn btn-amber">
          Review {formatInt(sum("ready"))} videos waiting to post
        </Link>
      )}
    </>
  );
}

/* ---------- Testing ---------- */

function Testing({ s }: { s: MapSnapshot }) {
  const t = s.testSummary;
  if (t.total === 0) return <Empty>No ad tests yet.</Empty>;
  const proposed = new Map(s.proposalTests.map((x) => [x.id, x.proposedIncrease]));
  const budgetPending = s.approvals.some((a) => a.kind === "budget");
  const simulated = s.testRows.filter((r) => r.isSimulated).length;
  const hours = s.testHours === null ? "test window not recorded" : `${formatInt(s.testHours)}-hour window`;
  const allSim = simulatedTag(s.allTime.adTests, s.allTime.adTestsSimulated);
  return (
    <>
      <p className="big-line">
        Ad tests, {hours} · <Num value={t.total} /> tests so far{allSim && <> <Tag>{allSim}</Tag></>}:{" "}
        <span className="t-good">
          <Num value={t.winners} /> winners
        </span>
        , <Num value={t.testing} /> testing, <Num value={t.paused} /> paused
      </p>
      {s.mode === "sandbox" && <p className="note">Sandbox: recorded stats, no live spend (sandbox: not spent).</p>}
      {(s.isDemo || simulated > 0) && (
        <p className="note">
          {s.isDemo ? "Rows marked demo are sample records. " : ""}
          {simulated > 0 ? `${simulated} of these rows are simulated stats, not numbers from a live ad account.` : ""}
        </p>
      )}
      <div className="table-scroll">
        <table className="table">
          <caption className="mini-label">
            Top {s.testRows.length} of {formatInt(t.total)} (all time)
          </caption>
          <thead>
            <tr>
              <th scope="col">Video</th>
              <th scope="col">Platform</th>
              <th scope="col">3 s hold</th>
              <th scope="col">CTR</th>
              <th scope="col">Budget</th>
              <th scope="col">State</th>
            </tr>
          </thead>
          <tbody>
            {s.testRows.map((r) => (
              <tr key={r.id}>
                <th scope="row" className="num">
                  {r.videoId} <DataFlags demo={r.isDemo} simulated={r.isSimulated} />
                </th>
                <td>{platformLabel(r.platform)}</td>
                <td className="num">
                  <span className="hold">
                    <span className="hold-bar" style={{ width: `${r.hold3s * 100}%` }} aria-hidden="true" />
                    {formatPct(r.hold3s, 0)}
                  </span>
                </td>
                <td className="num">{formatPct(r.ctr, 2)}</td>
                <td className="num">
                  {formatMoney(r.budget)}
                  <span className="stat-unit">a day</span>
                  {proposed.has(r.id) && (
                    <span className={budgetPending ? "t-waiting" : "t-good"}>
                      {" "}
                      +{formatMoney(proposed.get(r.id)!)}
                    </span>
                  )}
                </td>
                <td>
                  <span className={`test-state test-${r.state}`}>
                    {r.state === "winner" ? "Winner" : r.state === "testing" ? "Testing" : "Paused"}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {budgetPending && (
        <Link href="/approve" className="btn btn-amber">
          Budget moves wait for you
        </Link>
      )}
    </>
  );
}
