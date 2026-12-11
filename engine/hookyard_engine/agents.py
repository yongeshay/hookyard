"""Named workers (agents) and the job-type handler registry, grouped by department."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

DEPARTMENTS = ("trends", "scripts", "creators", "voice", "edit", "variants", "publishing", "testing")


@dataclass(frozen=True)
class Agent:
    name: str
    department: str


_AGENT_NAMES = {
    "trends": ["Trend scanner", "Hook miner", "Format spotter", "Ad library reader"],
    "scripts": ["Hook writer", "Script writer", "Claims checker"],
    "creators": ["Avatar caster", "Set dresser", "Lip sync check"],
    "voice": ["Voice caster", "Read director", "Pacing check"],
    "edit": ["Cutter", "Caption burner", "B-roll picker", "Music matcher"],
    "variants": ["Hook swapper"],
    "publishing": ["Scheduler", "Ad uploader"],
    "testing": ["Hook tester", "Winner picker", "Budget mover"],
}
AGENTS: dict[str, Agent] = {n: Agent(n, d) for d, names in _AGENT_NAMES.items() for n in names}


def agent(name: str) -> Agent:
    return AGENTS[name]  # KeyError on an unregistered agent is intended


@dataclass(frozen=True)
class Handler:
    job_type: str
    department: str
    fn: Callable
    long_running: bool = False   # True: runs outside the worker's transaction (slow remote calls); the handler commits
                                 # its rows and completes the job itself in one short transaction (see runtime.finish)


HANDLERS: dict[str, Handler] = {}


def handler(job_type: str, department: str, long_running: bool = False):
    """Register fn(ctx, payload) -> dict as the handler for a job type."""
    if department not in DEPARTMENTS:
        raise ValueError(f"unknown department {department!r}")

    def deco(fn: Callable) -> Callable:
        HANDLERS[job_type] = Handler(job_type, department, fn, long_running)
        return fn

    return deco
