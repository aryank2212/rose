"""A board of jobs Rose is running at once, with progress for the HUD."""

from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .context import Context


@dataclass
class Job:
    id: int
    title: str
    progress: float = 0.0  # 0..1
    status: str = "running"  # running, done, failed, cancelled
    note: str = ""
    started: float = field(default_factory=time.time)
    task: Any = None


class JobBoard:
    def __init__(self) -> None:
        self.jobs: dict[int, Job] = {}
        self._ids = itertools.count(1)
        self.listeners: list[Any] = []

    def add(self, title: str, task: Any = None) -> Job:
        job = Job(next(self._ids), title, task=task)
        self.jobs[job.id] = job
        self._changed()
        return job

    def progress(self, job_id: int, value: float, note: str = "") -> None:
        job = self.jobs.get(job_id)
        if job:
            job.progress = max(0.0, min(1.0, value))
            job.note = note or job.note
            self._changed()

    def finish(self, job_id: int, status: str = "done", note: str = "") -> None:
        job = self.jobs.get(job_id)
        if job:
            job.status, job.note = status, note or job.note
            if status == "done":
                job.progress = 1.0
            self._changed()

    def running(self) -> list[Job]:
        return [j for j in self.jobs.values() if j.status == "running"]

    def recent(self, n: int = 8) -> list[Job]:
        return sorted(self.jobs.values(), key=lambda j: j.started, reverse=True)[:n]

    def snapshot(self) -> list[dict[str, Any]]:
        return [{"id": j.id, "title": j.title, "progress": round(j.progress, 2), "status": j.status,
                 "note": j.note} for j in self.recent()]

    def _changed(self) -> None:
        for fn in list(self.listeners):
            try:
                fn(self)
            except Exception:  # noqa: BLE001, S110
                pass


def get_jobs(ctx: "Context") -> JobBoard:
    board = ctx.extras.get("jobs")
    if board is None:
        board = ctx.extras["jobs"] = JobBoard()
    return board
