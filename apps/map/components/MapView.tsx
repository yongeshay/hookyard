"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useStore } from "./store";
import { Header } from "./Header";
import { Num } from "./Num";
import { WeekFigures } from "./WeekFigures";
import { StartMaking } from "./StartMaking";
import { VideoThumb } from "./VideoThumb";
import { VideoSheet } from "./VideoSheet";
import { DepartmentDetail } from "./DepartmentDetail";
import { PlayTourButton, TourFrame, TourOverlay, needsFrame, useTour } from "./Tour";
import { EmptyState } from "./EmptyState";
import { inputStatuses, summarizeDepartments, totalAgents, weekStats } from "@/lib/data/derive";
import { formatTime } from "@/lib/format";
import { formatWindow } from "@/lib/data/week";
import type { AgentState, DepartmentId, DepartmentSummary, LogEntry } from "@/lib/data/types";

const STATE_LABEL: Record<AgentState, string> = {
  idle: "idle",
  working: "working",
  waiting: "waiting for you",
};

/** Clockwise around the hub; cell centres for the connector lines (percent). */
const LAYOUT: Record<DepartmentId, { area: string; x: number; y: number }> = {
  trends: { area: "a", x: 16.7, y: 16.7 },
  scripts: { area: "b", x: 50, y: 16.7 },
  creators: { area: "c", x: 83.3, y: 16.7 },
  voice: { area: "d", x: 83.3, y: 50 },
  edit: { area: "e", x: 83.3, y: 83.3 },
  variants: { area: "f", x: 50, y: 83.3 },
  publishing: { area: "g", x: 16.7, y: 83.3 },
  testing: { area: "h", x: 16.7, y: 50 },
};

const LOG_LABEL: Record<LogEntry["status"], string> = {
  done: "done",
  waiting: "waiting for you",
  running: "running",
  failed: "failed",
};

export function StatePill({ state }: { state: AgentState }) {
  return (
    <span className={`state state-${state}`}>
      <span className="dot" aria-hidden="true" />
      {STATE_LABEL[state]}
    </span>
  );
}

function DeptCard({ d, onOpen }: { d: DepartmentSummary; onOpen: () => void }) {
  return (
    <button
      type="button"
      className={`dept dept-${d.state}`}
      style={{ gridArea: LAYOUT[d.id].area }}
      onClick={onOpen}
      aria-label={`${d.name}: ${d.agentCount} agents, ${STATE_LABEL[d.state]}. Open details`}
    >
      <span className="dept-head">
        <span className="dept-no">{d.number}</span>
        <span className="dept-name">{d.name}</span>
        <span className="dept-count">
          <Num value={d.agentCount} /> <span className="dept-count-label">agents</span>
        </span>
      </span>
      <span className="dept-roles">
        {d.roles.map((r) => (
          <span key={r.role} className={`role role-${r.state}`}>
            <span className="dot" aria-hidden="true" />
            <span className="role-name">{r.role}</span>
            <span className="role-count">×{r.count}</span>
            <span className="role-state">{STATE_LABEL[r.state]}</span>
          </span>
        ))}
      </span>
      <span className="dept-open" aria-hidden="true">
        Open →
      </span>
    </button>
  );
}

export function MapView() {
  const { hasProfiles } = useStore();
  return hasProfiles ? <MapBody /> : <EmptyState />;
}

function MapBody() {
  const { snapshot, openDepartment, settings, scope, setScope } = useStore();
  const tour = useTour();
  const [frame, setFrame] = useState(false);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- depends on the window size, known after mount
    setFrame(needsFrame());
  }, []);
  const depts = useMemo(() => summarizeDepartments(snapshot.agents), [snapshot.agents]);
  const inputs = inputStatuses(snapshot.profile);
  const week = weekStats(snapshot, scope);
  const wall = scope === "week" ? snapshot.recentVideos : snapshot.recentVideosAll;
  const total = totalAgents(snapshot.agents);
  const working = snapshot.agents.filter((a) => a.state === "working").length;
  const waiting = snapshot.agents.filter((a) => a.state === "waiting").length;
  const connected = inputs.filter((i) => i.connected).length;
  const range = scope === "week" ? formatWindow(snapshot.window) : "all time";

  const rows = [0, 1, 2].map((row) => wall.filter((_, i) => i % 3 === row));

  // Deep link: /#dept=testing opens that department after client navigation too.
  useEffect(() => {
    const m = window.location.hash.match(/dept=([a-z]+)/);
    if (m) openDepartment(m[1] as DepartmentId);
  }, [openDepartment]);

  if (frame) return <TourFrame />;

  return (
    <>
      <Header />
      <main className="map" id="main">
        <div className="map-title">
          <div>
            <p className="eyebrow">
              {settings.appName} map · {snapshot.mode === "sandbox" ? "sandbox mode, nothing posts or spends" : "live"}
            </p>
            <h1>
              {snapshot.profile.name}
              <span className="h1-sub"> · {snapshot.profile.product || "no product yet"}</span>
            </h1>
          </div>
          <PlayTourButton tour={tour} />
          <p className="legend">
            <span className="state state-working">
              <span className="dot" aria-hidden="true" />
              working by itself
            </span>
            <span className="state state-waiting">
              <span className="dot" aria-hidden="true" />
              waiting for you
            </span>
          </p>
        </div>

        <section className="panel" aria-labelledby="sec-inputs">
          <h2 id="sec-inputs" className="sec-label">
            <span className="sec-no">01</span> What it starts from
            <span className="sec-meta">
              <Num value={connected} /> of <Num value={inputs.length} /> connected
            </span>
          </h2>
          <ul className="chips">
            {inputs.map((i) => (
              <li key={i.kind} className={`chip ${i.connected ? "chip-on" : i.state === "builtin" ? "chip-builtin" : "chip-off"}`}>
                <span className="chip-mark" aria-hidden="true">
                  {i.connected ? "●" : i.state === "builtin" ? "◐" : "○"}
                </span>
                {i.label}
                <span className="chip-state">{i.connected ? "connected" : i.state === "builtin" ? (i.note ?? "built-in list, not live") : "missing"}</span>
              </li>
            ))}
          </ul>
          <StartMaking />
        </section>

        <section className="floor-wrap" aria-labelledby="sec-floor">
          <h2 id="sec-floor" className="sec-label">
            <span className="sec-no">02</span> Departments
            <span className="sec-meta">click a department to open it</span>
          </h2>
          <div className="floor">
            <svg className="floor-lines" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
              {depts.map((d) => (
                <line
                  key={d.id}
                  x1="50"
                  y1="50"
                  x2={LAYOUT[d.id].x}
                  y2={LAYOUT[d.id].y}
                  className={`flow flow-${d.state}`}
                  vectorEffect="non-scaling-stroke"
                />
              ))}
            </svg>
            <div className="hub" style={{ gridArea: "hub" }}>
              <span className="hub-ring" aria-hidden="true" />
              <span className="hub-num">
                <Num value={total} />
              </span>
              <span className="hub-label">AI agents</span>
              <span className="hub-sub">
                <span className="t-working">
                  <Num value={working} /> working
                </span>
                {" · "}
                <span className="t-waiting">
                  <Num value={waiting} /> waiting for you
                </span>
              </span>
            </div>
            {depts.map((d) => (
              <DeptCard key={d.id} d={d} onOpen={() => openDepartment(d.id)} />
            ))}
          </div>
        </section>

        <section className="panel" aria-labelledby="sec-week">
          <h2 id="sec-week" className="sec-label">
            <span className="sec-no">03</span> {scope === "week" ? "This week" : "All time"}
            <span className="sec-meta">
              <span className="week-range">{range}</span>
              <span className="scope-toggle" role="group" aria-label="Period">
                <button type="button" className={scope === "week" ? "is-on" : ""} aria-pressed={scope === "week"} onClick={() => setScope("week")}>
                  This week
                </button>
                <button type="button" className={scope === "all" ? "is-on" : ""} aria-pressed={scope === "all"} onClick={() => setScope("all")}>
                  All time
                </button>
              </span>
            </span>
          </h2>
          <dl className="stats">
            <WeekFigures stats={week} />
          </dl>
          <p className="note stats-note">
            Videos made = base videos + their variants. Hooks tested and winners come from ad-test stats; spend is the daily budget you approved.
          </p>
        </section>

        <div className="lower">
          <section className="panel log-panel" aria-labelledby="sec-log">
            <h2 id="sec-log" className="sec-label">
              <span className="sec-no">04</span> Agent log
              {snapshot.approvals.length > 0 && (
                <Link href="/approve" className="sec-link">
                  Open approvals →
                </Link>
              )}
            </h2>
            {snapshot.log.length === 0 ? (
              <p className="empty">No agent activity yet for this profile.</p>
            ) : (
              <ol className="log">
                {snapshot.log.map((l) => (
                  <li key={l.id} className={`log-line log-${l.status}`}>
                    <time dateTime={l.at} className="log-time">
                      {formatTime(l.at)}
                    </time>
                    <span className="log-agent">{l.agentName}</span>
                    <span className="log-msg">{l.message}</span>
                    <span className={`log-status status-${l.status}`}>
                      {LOG_LABEL[l.status]}
                    </span>
                  </li>
                ))}
              </ol>
            )}
          </section>

          <section className="panel wall-panel" aria-labelledby="sec-wall">
            <h2 id="sec-wall" className="sec-label">
              <span className="sec-no">05</span> {scope === "week" ? "Made this week" : "Made, all time"}
              <span className="sec-meta">
                latest <Num value={wall.length} /> of <Num value={week.videosMade} />
              </span>
            </h2>
            {wall.length === 0 ? (
              <p className="empty">{scope === "week" ? "No videos made this week yet." : "No videos yet."} They appear here as the Edit department finishes them.</p>
            ) : (
              <div className="wall" tabIndex={0} aria-label="Recent videos, scroll sideways">
                {rows.map((row, ri) => (
                  <div key={ri} className={`wall-row wall-row-${ri}`}>
                    {row.map((v) => (
                      <VideoThumb key={v.id} v={v} size="sm" />
                    ))}
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
        <footer className="foot">
          {snapshot.isDemo
            ? "Demo data: a fictional brand with seeded sample records. Every number is counted from those records."
            : "Live data."}
        </footer>
      </main>
      <DepartmentDetail />
      <TourOverlay tour={tour} />
      <VideoSheet />
    </>
  );
}
