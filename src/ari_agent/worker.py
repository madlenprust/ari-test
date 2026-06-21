from __future__ import annotations

import time
from typing import Callable, Optional

from .agent import AriAgent, RunReport
from .models import JobRecord


class JobWorkerService:
    def __init__(
        self,
        agent: AriAgent,
        sleep_fn: Optional[Callable[[float], None]] = None,
    ) -> None:
        self.agent = agent
        self.sleep_fn = sleep_fn or time.sleep

    def run_once(
        self,
        limit: int = 3,
        execute: bool = True,
        on_report: Optional[Callable[[JobRecord, RunReport], None]] = None,
        progress_emitter_factory=None,
    ) -> list[tuple[JobRecord, RunReport]]:
        reports = self.agent.resume_due_jobs(
            limit=limit,
            execute=execute,
            progress_emitter_factory=progress_emitter_factory,
        )
        if on_report:
            for job, report in reports:
                on_report(job, report)
        return reports

    def run_forever(
        self,
        interval_sec: float = 10.0,
        limit: int = 3,
        execute: bool = True,
        on_report: Optional[Callable[[JobRecord, RunReport], None]] = None,
        progress_emitter_factory=None,
    ) -> None:
        sleep_interval = max(1.0, float(interval_sec))
        while True:
            self.run_once(
                limit=limit,
                execute=execute,
                on_report=on_report,
                progress_emitter_factory=progress_emitter_factory,
            )
            self.sleep_fn(sleep_interval)
