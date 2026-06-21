from __future__ import annotations

from typing import Final


JOB_STATUS_QUEUED: Final[str] = "queued"
JOB_STATUS_RUNNING: Final[str] = "running"
JOB_STATUS_RETHINKING: Final[str] = "rethinking"
JOB_STATUS_RETRY_WAIT: Final[str] = "retry_wait"
JOB_STATUS_NEED_USER: Final[str] = "need_user"
JOB_STATUS_PAUSED: Final[str] = "paused"
JOB_STATUS_STOPPED: Final[str] = "stopped"
JOB_STATUS_DONE: Final[str] = "done"

ACTIVE_JOB_STATUSES: Final[set[str]] = {
    JOB_STATUS_RUNNING,
    JOB_STATUS_RETHINKING,
}

RESUMABLE_JOB_STATUSES: Final[set[str]] = {
    JOB_STATUS_QUEUED,
    JOB_STATUS_RETRY_WAIT,
}

TERMINAL_JOB_STATUSES: Final[set[str]] = {
    JOB_STATUS_NEED_USER,
    JOB_STATUS_PAUSED,
    JOB_STATUS_STOPPED,
    JOB_STATUS_DONE,
}

ALLOWED_JOB_TRANSITIONS: Final[dict[str, set[str]]] = {
    JOB_STATUS_QUEUED: {
        JOB_STATUS_QUEUED,
        JOB_STATUS_RUNNING,
        JOB_STATUS_NEED_USER,
        JOB_STATUS_PAUSED,
        JOB_STATUS_STOPPED,
        JOB_STATUS_DONE,
    },
    JOB_STATUS_RUNNING: {
        JOB_STATUS_RUNNING,
        JOB_STATUS_RETHINKING,
        JOB_STATUS_RETRY_WAIT,
        JOB_STATUS_NEED_USER,
        JOB_STATUS_PAUSED,
        JOB_STATUS_STOPPED,
        JOB_STATUS_DONE,
    },
    JOB_STATUS_RETHINKING: {
        JOB_STATUS_RETHINKING,
        JOB_STATUS_RUNNING,
        JOB_STATUS_RETRY_WAIT,
        JOB_STATUS_NEED_USER,
        JOB_STATUS_PAUSED,
        JOB_STATUS_STOPPED,
        JOB_STATUS_DONE,
    },
    JOB_STATUS_RETRY_WAIT: {
        JOB_STATUS_RETRY_WAIT,
        JOB_STATUS_RUNNING,
        JOB_STATUS_NEED_USER,
        JOB_STATUS_PAUSED,
        JOB_STATUS_STOPPED,
        JOB_STATUS_DONE,
    },
    JOB_STATUS_NEED_USER: {
        JOB_STATUS_NEED_USER,
        JOB_STATUS_QUEUED,
        JOB_STATUS_PAUSED,
        JOB_STATUS_STOPPED,
        JOB_STATUS_RUNNING,
    },
    JOB_STATUS_PAUSED: {
        JOB_STATUS_PAUSED,
        JOB_STATUS_QUEUED,
        JOB_STATUS_STOPPED,
        JOB_STATUS_DONE,
    },
    JOB_STATUS_STOPPED: {
        JOB_STATUS_STOPPED,
        JOB_STATUS_QUEUED,
    },
    JOB_STATUS_DONE: {
        JOB_STATUS_DONE,
    },
}


def can_transition_job_status(current_status: str, next_status: str) -> bool:
    return next_status in ALLOWED_JOB_TRANSITIONS.get(current_status, set())
