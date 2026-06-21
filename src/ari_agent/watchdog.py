from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional

from .job_state import JOB_STATUS_QUEUED, JOB_STATUS_RETHINKING, JOB_STATUS_RETRY_WAIT, JOB_STATUS_RUNNING
from .memory import MemoryStore
from .models import JobRecord


@dataclass
class WatchdogReport:
    scanned_at: float
    recovered_jobs: List[JobRecord] = field(default_factory=list)
    due_jobs: List[JobRecord] = field(default_factory=list)
    active_job_count: int = 0
    queued_job_count: int = 0
    retry_wait_job_count: int = 0


class JobWatchdog:
    def __init__(
        self,
        store: MemoryStore,
        stale_after_sec: float = 180.0,
        sleep_fn: Optional[Callable[[float], None]] = None,
    ) -> None:
        self.store = store
        self.stale_after_sec = max(1.0, float(stale_after_sec))
        self.sleep_fn = sleep_fn or time.sleep

    def inspect(self, due_limit: int = 20, now: Optional[float] = None) -> WatchdogReport:
        current_time = float(now or time.time())
        recovered_jobs = self.store.recover_stale_jobs(self.stale_after_sec, now=current_time)
        due_jobs = self.store.list_resumable_jobs(limit=due_limit, now=current_time)
        return WatchdogReport(
            scanned_at=current_time,
            recovered_jobs=recovered_jobs,
            due_jobs=due_jobs,
            active_job_count=self.store.count_jobs(statuses=[JOB_STATUS_RUNNING, JOB_STATUS_RETHINKING]),
            queued_job_count=self.store.count_jobs(statuses=[JOB_STATUS_QUEUED]),
            retry_wait_job_count=self.store.count_jobs(statuses=[JOB_STATUS_RETRY_WAIT]),
        )

    def run_forever(
        self,
        interval_sec: float = 10.0,
        due_limit: int = 20,
        on_report: Optional[Callable[[WatchdogReport], None]] = None,
    ) -> None:
        sleep_interval = max(1.0, float(interval_sec))
        while True:
            report = self.inspect(due_limit=due_limit)
            if on_report:
                on_report(report)
            self.sleep_fn(sleep_interval)
