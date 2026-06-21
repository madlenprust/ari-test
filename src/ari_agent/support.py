from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Callable, Dict, Iterable, Optional
import zipfile

from . import __version__
from .agent import AriAgent
from .bootstrap import format_first_run, format_provider_doctor
from .config import AgentConfig
from .diagnostics import RuntimeDoctor


SECRET_KEY_PATTERN = re.compile(r"(token|key|secret|password|cookie|credential|passphrase|auth)", re.IGNORECASE)
BOT_TOKEN_PATTERN = re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b")
API_KEY_PATTERN = re.compile(r"\b(?:sk|rk|ghp|github_pat)_[A-Za-z0-9_-]{8,}\b", re.IGNORECASE)


def redact_text(text: str) -> str:
    redacted_lines = []
    for raw_line in str(text).splitlines():
        line = raw_line
        if "=" in line:
            key, value = line.split("=", 1)
            if SECRET_KEY_PATTERN.search(key):
                line = "{0}=[REDACTED]".format(key)
            else:
                line = "{0}={1}".format(key, value)
        line = BOT_TOKEN_PATTERN.sub("[REDACTED_BOT_TOKEN]", line)
        line = API_KEY_PATTERN.sub("[REDACTED_API_KEY]", line)
        redacted_lines.append(line)
    return "\n".join(redacted_lines)


def redact_object(value):
    if isinstance(value, dict):
        result = {}
        for key, nested in value.items():
            if SECRET_KEY_PATTERN.search(str(key)):
                result[key] = "[REDACTED]"
            else:
                result[key] = redact_object(nested)
        return result
    if isinstance(value, list):
        return [redact_object(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


def _safe_read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        return "Could not read {0}: {1}".format(path, exc)


def _run_command(command: list[str]) -> str:
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as exc:
        return "Command unavailable: {0}: {1}".format(" ".join(command), exc)
    body = (result.stdout or "") + (("\n" + result.stderr) if result.stderr else "")
    body = body.strip()
    if not body:
        body = "(no output)"
    return body


def _journal_text(service_name: str, lines: int = 120) -> str:
    if shutil.which("journalctl") is None:
        return "journalctl is not available"
    return _run_command(["journalctl", "--user", "-u", service_name, "-n", str(lines), "--no-pager"])


def _systemd_status_text(service_names: Iterable[str]) -> str:
    if shutil.which("systemctl") is None:
        return "systemctl is not available"
    return _run_command(["systemctl", "--user", "--no-pager", "--full", "status", *service_names])


def build_support_bundle(
    agent: AriAgent,
    output_dir: Optional[Path] = None,
    *,
    journal_reader: Optional[Callable[[str, int], str]] = None,
    status_reader: Optional[Callable[[Iterable[str]], str]] = None,
    now_fn: Optional[Callable[[], datetime]] = None,
    journal_lines: int = 120,
) -> Path:
    config = agent.config
    doctor = RuntimeDoctor(config, agent.store, agent.provider_registry)
    report = doctor.inspect()
    created_at = (now_fn or (lambda: datetime.now(timezone.utc)))()
    stamp = created_at.strftime("%Y%m%d-%H%M%S")
    support_dir = (output_dir or (config.data_dir / "support")).resolve()
    support_dir.mkdir(parents=True, exist_ok=True)
    bundle_path = support_dir / "ari-support-{0}.zip".format(stamp)
    temp_dir = Path(tempfile.mkdtemp(prefix="ari-support-", dir=str(support_dir)))
    try:
        summary_lines = [
            "Ari support bundle",
            "created_at_utc={0}".format(created_at.isoformat()),
            "version={0}".format(__version__),
            "workspace_root={0}".format(config.workspace_root),
            "data_dir={0}".format(config.data_dir),
            "doctor_summary={0}".format(report.summary),
            "providers={0}".format(report.provider_count),
            "jobs_active={0}".format(report.active_jobs),
            "jobs_queued={0}".format(report.queued_jobs),
            "jobs_blocked={0}".format(report.blocked_jobs),
            "jobs_paused={0}".format(report.paused_jobs),
            "jobs_done={0}".format(report.done_jobs),
        ]
        (temp_dir / "summary.txt").write_text("\n".join(summary_lines) + "\n", encoding="utf-8")
        (temp_dir / "doctor.txt").write_text(redact_text(_format_doctor_plain(report)), encoding="utf-8")
        (temp_dir / "first-run.txt").write_text(redact_text(format_first_run(report)), encoding="utf-8")
        (temp_dir / "provider-doctor.txt").write_text(
            redact_text(format_provider_doctor(config, agent.list_providers(), overrides=agent.list_task_model_overrides())),
            encoding="utf-8",
        )

        jobs = agent.list_jobs(limit=12)
        jobs_lines = []
        events_lines = []
        for job in jobs:
            snapshot = agent.job_status_snapshot(job)
            jobs_lines.append(
                "{0} | {1} | {2} | step={3} | phase={4} | attempts={5} retries={6} rethinks={7}".format(
                    snapshot.get("job_id", ""),
                    snapshot.get("status", ""),
                    snapshot.get("summary", snapshot.get("task", "")),
                    snapshot.get("current_step_title", ""),
                    snapshot.get("progress_phase", ""),
                    snapshot.get("attempt_count", 0),
                    snapshot.get("retry_count", 0),
                    snapshot.get("rethink_count", 0),
                )
            )
            events = agent.recent_task_events(job.task, limit=6)
            if events:
                events_lines.append("JOB {0} | TASK {1}".format(job.id, job.task))
                for event in events:
                    events_lines.append("- [{0}] {1}".format(event.status, event.observation))
                events_lines.append("")
        (temp_dir / "jobs.txt").write_text("\n".join(jobs_lines or ["No jobs found."]) + "\n", encoding="utf-8")
        (temp_dir / "recent-events.txt").write_text(redact_text("\n".join(events_lines or ["No recent events found."])) + "\n", encoding="utf-8")

        runtime_payload = {}
        if config.runtime_config_path.exists():
            try:
                runtime_payload = json.loads(config.runtime_config_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                runtime_payload = {"error": str(exc)}
        (temp_dir / "runtime.json").write_text(
            json.dumps(redact_object(runtime_payload), ensure_ascii=True, indent=2) + "\n",
            encoding="utf-8",
        )
        env_text = _safe_read_text(config.linux_env_path) if config.linux_env_path.exists() else "env file not found"
        (temp_dir / "ari.env").write_text(redact_text(env_text) + "\n", encoding="utf-8")

        services = ("ari-telegram.service", "ari-worker.service", "ari-watchdog.service")
        status_text = (status_reader or _systemd_status_text)(services)
        (temp_dir / "systemd-status.txt").write_text(redact_text(status_text) + "\n", encoding="utf-8")
        for service_name in services:
            log_text = (journal_reader or _journal_text)(service_name, journal_lines)
            filename = service_name.replace(".service", "") + ".log"
            (temp_dir / filename).write_text(redact_text(log_text) + "\n", encoding="utf-8")

        with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(temp_dir.iterdir()):
                archive.write(path, arcname=path.name)
        return bundle_path
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def _format_doctor_plain(report) -> str:
    lines = [
        "doctor: {0}".format(getattr(report, "summary", "ok")),
        "jobs active={0} queued={1} blocked={2} paused={3} done={4}".format(
            getattr(report, "active_jobs", 0),
            getattr(report, "queued_jobs", 0),
            getattr(report, "blocked_jobs", 0),
            getattr(report, "paused_jobs", 0),
            getattr(report, "done_jobs", 0),
        ),
        "providers: {0}".format(getattr(report, "provider_count", 0)),
    ]
    for check in getattr(report, "checks", []):
        lines.append("[{0}] {1}: {2}".format(check.level, check.label, check.detail))
    if getattr(report, "actions", []):
        lines.append("next steps:")
        for action in report.actions:
            lines.append("- {0}".format(action.detail))
            if action.command:
                lines.append("  cmd: {0}".format(action.command))
    return "\n".join(lines) + "\n"
