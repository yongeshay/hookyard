/**
 * Pipeline state of one profile, read from the jobs table and agent_log. Pure, so it is tested without a database.
 * The engine uses the state name `waiting_for_gpu_budget` when the GPU budget is used up: since migration 008 it is
 * a `jobs.status` value, checked first; older rows carry it in the job result, payload or the start of last_error.
 */
import { departmentName } from "./catalog";
import type { DepartmentId, PipelineState } from "./types";

export const GPU_WAIT_STATE = "waiting_for_gpu_budget";
export const START_JOB_TYPE = "pipeline.start_brief";

export interface JobRow {
  type: string;
  status: string;
  /** The state name when the engine recorded one outside `status` (result.state, payload.state or last_error). */
  state_hint: string | null;
  last_error: string | null;
  updated_at: Date | string;
}

export interface PipelineInput {
  /** Jobs of this profile that are queued, running or waiting, plus the latest start job (any status). */
  jobs: JobRow[];
  latestRunningLog: { department: string; at: Date | string } | null;
  openApprovals: number;
}

const iso = (d: Date | string) => new Date(d).toISOString();
const DEPTS: DepartmentId[] = ["trends", "scripts", "creators", "voice", "edit", "variants", "publishing", "testing"];
const deptOfType = (t: string): DepartmentId | null => {
  const head = t.split(".")[0];
  if (head === "render") return "edit";
  return (DEPTS as string[]).includes(head) ? (head as DepartmentId) : null;
};

export function derivePipeline(i: PipelineInput): PipelineState {
  // The job's own status comes first (migration 008 allows `waiting_for_gpu_budget` there); the result/payload state
  // and the start of last_error are the older ways the engine said it.
  const waitingGpu =
    i.jobs.find((j) => j.status === GPU_WAIT_STATE) ??
    i.jobs.find((j) => j.state_hint === GPU_WAIT_STATE || (j.last_error ?? "").startsWith(GPU_WAIT_STATE));
  if (waitingGpu) {
    return {
      kind: "waiting_for_gpu_budget",
      label: "Waiting: GPU budget used up this month",
      detail: "The engine continues when the budget allows more GPU work.",
      stage: deptOfType(waitingGpu.type),
      at: iso(waitingGpu.updated_at),
    };
  }
  const running = i.jobs.filter((j) => j.status === "running");
  const queued = i.jobs.filter((j) => j.status === "queued");
  if (running.length) {
    const stage = (i.latestRunningLog ? (i.latestRunningLog.department as DepartmentId) : null) ?? deptOfType(running[0].type);
    const known = stage && DEPTS.includes(stage) ? stage : deptOfType(running[0].type);
    return {
      kind: "running",
      label: known ? `Running: ${departmentName(known)}` : "Running",
      detail: `${running.length} ${running.length === 1 ? "job" : "jobs"} running, ${queued.length} queued behind ${running.length === 1 ? "it" : "them"}.`,
      stage: known,
      at: iso(running[0].updated_at),
    };
  }
  if (queued.length) {
    const only = queued.length === 1 && queued[0].type === START_JOB_TYPE;
    return {
      kind: "queued",
      label: only ? "Queued: waiting for the engine to pick it up" : "Queued",
      detail: only ? "The start request is saved. Nothing runs until the engine worker is running." : `${queued.length} jobs queued.`,
      stage: null,
      at: iso(queued[0].updated_at),
    };
  }
  if (i.openApprovals > 0) {
    return {
      kind: "waiting_for_approval",
      label: "Waiting for your approval",
      detail: `${i.openApprovals} ${i.openApprovals === 1 ? "approval waits" : "approvals wait"} for you on the Approve screen.`,
      stage: null,
      at: null,
    };
  }
  const start = i.jobs.find((j) => j.type === START_JOB_TYPE);
  if (start && (start.status === "dead" || start.status === "failed")) {
    return {
      kind: "failed",
      label: "Stopped with an error",
      detail: start.last_error ? start.last_error.slice(0, 160) : "No error text recorded.",
      stage: null,
      at: iso(start.updated_at),
    };
  }
  if (start && start.status === "done") {
    return { kind: "done", label: "Last run finished", detail: null, stage: null, at: iso(start.updated_at) };
  }
  return { kind: "not_started", label: "Not started", detail: "No start request has been made for this profile.", stage: null, at: null };
}
