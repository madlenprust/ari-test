from __future__ import annotations

from dataclasses import dataclass, field
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import time
from typing import Callable, List, Optional

from .config import AgentConfig
from .job_state import (
    JOB_STATUS_DONE,
    JOB_STATUS_NEED_USER,
    JOB_STATUS_PAUSED,
    JOB_STATUS_QUEUED,
    JOB_STATUS_RETHINKING,
    JOB_STATUS_RETRY_WAIT,
    JOB_STATUS_RUNNING,
    JOB_STATUS_STOPPED,
)
from .memory import MemoryStore
from .provider_registry import ProviderRegistry


@dataclass
class DoctorCheck:
    level: str
    label: str
    detail: str


@dataclass
class DoctorAction:
    label: str
    detail: str
    command: str = ""


@dataclass
class DoctorReport:
    created_at: float
    checks: List[DoctorCheck] = field(default_factory=list)
    actions: List[DoctorAction] = field(default_factory=list)
    provider_count: int = 0
    active_jobs: int = 0
    queued_jobs: int = 0
    blocked_jobs: int = 0
    paused_jobs: int = 0
    done_jobs: int = 0

    @property
    def ok(self) -> bool:
        return not any(item.level == "error" for item in self.checks)

    @property
    def has_warnings(self) -> bool:
        return any(item.level == "warn" for item in self.checks)

    @property
    def summary(self) -> str:
        if not self.ok:
            return "attention needed"
        if self.has_warnings:
            return "ok with warnings"
        return "ok"


class RuntimeDoctor:
    def __init__(
        self,
        config: AgentConfig,
        store: MemoryStore,
        providers: ProviderRegistry,
        *,
        systemctl_status_fn: Optional[Callable[[str], str]] = None,
        systemctl_available_fn: Optional[Callable[[], bool]] = None,
        file_exists_fn: Optional[Callable[[Path], bool]] = None,
        linger_enabled_fn: Optional[Callable[[str], bool]] = None,
        env_file_values_fn: Optional[Callable[[Path], dict[str, str]]] = None,
        binary_exists_fn: Optional[Callable[[str], bool]] = None,
        module_available_fn: Optional[Callable[[str], bool]] = None,
    ) -> None:
        self.config = config
        self.store = store
        self.providers = providers
        self.systemctl_status_fn = systemctl_status_fn or self._default_systemctl_status
        self.systemctl_available_fn = systemctl_available_fn or (lambda: shutil.which("systemctl") is not None)
        self.file_exists_fn = file_exists_fn or (lambda path: path.exists())
        self.linger_enabled_fn = linger_enabled_fn or self._default_linger_enabled
        self.env_file_values_fn = env_file_values_fn or self._default_env_file_values
        self.binary_exists_fn = binary_exists_fn or (lambda name: shutil.which(name) is not None)
        self.module_available_fn = module_available_fn or self._default_module_available

    def inspect(self) -> DoctorReport:
        report = DoctorReport(created_at=time.time())
        env_values = self.env_file_values_fn(self.config.linux_env_path)
        token_value = self._effective_string("ARI_TELEGRAM_BOT_TOKEN", self.config.telegram_bot_token, env_values)
        telegram_configured = bool(token_value)
        admin_value = self._effective_string("ARI_TELEGRAM_ADMIN_CHAT_ID", self.config.telegram_admin_chat_id, env_values)
        auto_execute = self._effective_bool("ARI_TELEGRAM_AUTO_EXECUTE", self.config.telegram_auto_execute, env_values)
        inline_execution = self._effective_bool("ARI_TELEGRAM_INLINE_EXECUTION", self.config.telegram_inline_execution, env_values)
        resume_jobs = self._effective_bool("ARI_TELEGRAM_RESUME_JOBS", self.config.telegram_resume_jobs, env_values)

        if self.config.data_dir.exists():
            report.checks.append(DoctorCheck("ok", "data_dir", "Data directory exists."))
        else:
            report.checks.append(DoctorCheck("warn", "data_dir", "Data directory does not exist yet. Run `ari init` first."))

        if self.config.db_path.exists():
            report.checks.append(DoctorCheck("ok", "database", "SQLite store is present."))
        else:
            report.checks.append(DoctorCheck("warn", "database", "SQLite store is missing. Run `ari init` before starting services."))

        if self.file_exists_fn(self.config.linux_env_path):
            report.checks.append(DoctorCheck("ok", "env_file", "Ubuntu env file exists."))
        else:
            report.checks.append(
                DoctorCheck(
                    "warn",
                    "env_file",
                    "Ubuntu env file is missing: {0}".format(self.config.linux_env_path),
                )
            )
        env_data_dir = str(env_values.get("ARI_AGENT_DATA_DIR", "") or "").strip()
        if env_data_dir:
            if self._has_unexpanded_home(env_data_dir):
                report.checks.append(
                    DoctorCheck(
                        "warn",
                        "env_data_dir",
                        "Ubuntu env file still contains an unexpanded home shortcut for ARI_AGENT_DATA_DIR. Replace it with an absolute path.",
                    )
                )
            elif self._is_placeholder(env_data_dir):
                report.checks.append(
                    DoctorCheck(
                        "warn",
                        "env_data_dir",
                        "Ubuntu env file still contains a placeholder ARI_AGENT_DATA_DIR value. Replace it with an absolute path.",
                    )
                )
            else:
                report.checks.append(DoctorCheck("ok", "env_data_dir", "Ubuntu env file has a concrete ARI_AGENT_DATA_DIR path."))

        if token_value:
            report.checks.append(DoctorCheck("ok", "telegram_token", "Telegram bot token is configured."))
        else:
            report.checks.append(DoctorCheck("warn", "telegram_token", "Telegram bot token is not configured yet. Local CLI use is still available."))

        if admin_value:
            report.checks.append(DoctorCheck("ok", "telegram_admin", "Telegram admin chat id is configured."))
        else:
            report.checks.append(DoctorCheck("warn", "telegram_admin", "Telegram admin chat id is not configured."))

        if auto_execute:
            report.checks.append(DoctorCheck("ok", "auto_execute", "Autonomous execution is enabled."))
        else:
            report.checks.append(DoctorCheck("warn", "auto_execute", "Autonomous execution is disabled. Tasks will plan but not execute commands."))

        if auto_execute and not inline_execution:
            report.checks.append(
                DoctorCheck(
                    "ok",
                    "execution_mode",
                    "Telegram is configured for queue-only background-worker mode.",
                )
            )
        elif auto_execute and inline_execution:
            report.checks.append(
                DoctorCheck(
                    "warn",
                    "execution_mode",
                    "Telegram is configured for inline execution. This is good for local testing but not ideal for an always-on Ubuntu worker setup.",
                )
            )
        else:
            report.checks.append(
                DoctorCheck(
                    "warn",
                    "execution_mode",
                    "Telegram is in observation/planning mode because autonomous execution is disabled.",
                )
            )

        if inline_execution:
            report.checks.append(DoctorCheck("warn", "inline_execution", "Telegram is set to run jobs inline. This is fine for local testing, but background worker mode is safer for Ubuntu."))
        else:
            report.checks.append(DoctorCheck("ok", "inline_execution", "Telegram is in queue-only mode and will hand jobs to the background worker."))

        if resume_jobs:
            report.checks.append(DoctorCheck("warn", "resume_jobs", "Telegram service is allowed to resume jobs. Disable this if worker or watchdog is your recovery process."))
        else:
            report.checks.append(DoctorCheck("ok", "resume_jobs", "Telegram service will not duplicate watchdog recovery."))

        if not auto_execute and not inline_execution:
            report.checks.append(
                DoctorCheck(
                    "warn",
                    "worker_activation",
                    "Queue-only mode is set, but autonomous execution is disabled, so Telegram will not actually hand off runnable jobs yet.",
                )
            )

        self._inspect_systemd_runtime(report, include_telegram=telegram_configured)

        provider_list = self.providers.list_providers()
        report.provider_count = len(provider_list)
        if provider_list:
            report.checks.append(DoctorCheck("ok", "providers", "Configured providers: {0}".format(len(provider_list))))
        else:
            report.checks.append(DoctorCheck("warn", "providers", "No providers are configured yet."))

        self._inspect_attachment_runtime(report)

        report.active_jobs = self.store.count_jobs(statuses=[JOB_STATUS_RUNNING, JOB_STATUS_RETHINKING, JOB_STATUS_RETRY_WAIT])
        report.queued_jobs = self.store.count_jobs(statuses=[JOB_STATUS_QUEUED])
        report.blocked_jobs = self.store.count_jobs(statuses=[JOB_STATUS_NEED_USER, JOB_STATUS_STOPPED])
        report.paused_jobs = self.store.count_jobs(statuses=[JOB_STATUS_PAUSED])
        report.done_jobs = self.store.count_jobs(statuses=[JOB_STATUS_DONE])

        if report.active_jobs:
            report.checks.append(DoctorCheck("ok", "active_jobs", "Active jobs: {0}".format(report.active_jobs)))
        elif report.queued_jobs and self.config.telegram_auto_execute:
            report.checks.append(
                DoctorCheck(
                    "warn",
                    "active_jobs",
                    "Queued jobs exist but no active jobs are running right now. Worker or Telegram execution may be stalled.",
                )
            )
        else:
            report.checks.append(DoctorCheck("ok", "active_jobs", "No active jobs right now, which is normal for an idle runtime."))

        if report.blocked_jobs:
            report.checks.append(DoctorCheck("warn", "blocked_jobs", "Blocked or stopped jobs exist: {0}".format(report.blocked_jobs)))

        report.actions = self._recommended_actions(report)
        return report

    def _inspect_attachment_runtime(self, report: DoctorReport) -> None:
        if self.module_available_fn("pypdf"):
            report.checks.append(DoctorCheck("ok", "pypdf", "PDF text extraction support is available."))
        else:
            report.checks.append(DoctorCheck("warn", "pypdf", "PDF text extraction support is missing (`pypdf`)."))

        if self.module_available_fn("docx"):
            report.checks.append(DoctorCheck("ok", "python_docx", "DOCX extraction support is available."))
        else:
            report.checks.append(DoctorCheck("warn", "python_docx", "DOCX extraction support is missing (`python-docx`)."))

        if self.binary_exists_fn("tesseract"):
            report.checks.append(DoctorCheck("ok", "tesseract", "Image OCR support is available through tesseract."))
        else:
            report.checks.append(DoctorCheck("warn", "tesseract", "Image OCR support is missing (`tesseract`)."))

        if self.binary_exists_fn("pdftoppm"):
            report.checks.append(DoctorCheck("ok", "pdftoppm", "Scanned PDF OCR fallback is available through pdftoppm."))
        else:
            report.checks.append(DoctorCheck("warn", "pdftoppm", "Scanned PDF OCR fallback is missing (`pdftoppm` from poppler-utils)."))

    def _inspect_systemd_runtime(self, report: DoctorReport, include_telegram: bool = True) -> None:
        service_names = ["ari-worker.service", "ari-watchdog.service"]
        if include_telegram:
            service_names.insert(0, "ari-telegram.service")
        missing_units = [
            name for name in service_names if not self.file_exists_fn(self.config.systemd_user_dir / name)
        ]
        if missing_units:
            report.checks.append(
                DoctorCheck(
                    "warn",
                    "systemd_units",
                    "Missing user service files: {0}".format(", ".join(missing_units)),
                )
            )
        else:
            report.checks.append(DoctorCheck("ok", "systemd_units", "User service files are present."))

        username = os.getenv("USER", "").strip() or os.getenv("LOGNAME", "").strip()
        if username:
            if self.linger_enabled_fn(username):
                report.checks.append(
                    DoctorCheck("ok", "linger", "User lingering is enabled, so services can survive logout.")
                )
            else:
                report.checks.append(
                    DoctorCheck(
                        "warn",
                        "linger",
                        "User lingering does not look enabled. For always-on Ubuntu, run `sudo loginctl enable-linger {0}`.".format(
                            username
                        ),
                    )
                )

        if not self.systemctl_available_fn():
            report.checks.append(
                DoctorCheck("warn", "systemctl", "systemctl is not available, so live user-service status could not be checked.")
            )
            return

        for service_name in service_names:
            status = self.systemctl_status_fn(service_name)
            if status == "active":
                report.checks.append(DoctorCheck("ok", service_name, "{0} is active.".format(service_name)))
            elif status == "enabled":
                report.checks.append(
                    DoctorCheck("warn", service_name, "{0} is enabled but not active right now.".format(service_name))
                )
            elif status == "inactive":
                report.checks.append(
                    DoctorCheck("warn", service_name, "{0} exists but is inactive.".format(service_name))
                )
            elif status == "missing":
                report.checks.append(
                    DoctorCheck("warn", service_name, "{0} is not known to user systemd yet.".format(service_name))
                )
            else:
                report.checks.append(
                    DoctorCheck("warn", service_name, "{0} status is unclear: {1}".format(service_name, status))
                )

    def _recommended_actions(self, report: DoctorReport) -> List[DoctorAction]:
        actions: List[DoctorAction] = []
        labels = {item.label: item for item in report.checks}
        enabled_service_names = ["ari-worker.service", "ari-watchdog.service"]
        if not self._has_check(labels, "telegram_token", "warn"):
            enabled_service_names.insert(0, "ari-telegram.service")
        service_names = " ".join(enabled_service_names)
        env_example = "cp deploy/ubuntu/ari.env.example {0}".format(self.config.linux_env_path)
        systemd_reload = "systemctl --user daemon-reload && systemctl --user enable --now {0}".format(service_names)
        worker_status = "systemctl --user status ari-worker.service ari-watchdog.service"

        if self._has_check(labels, "data_dir", "warn") or self._has_check(labels, "database", "warn"):
            actions.append(
                DoctorAction(
                    label="init",
                    detail="Initialize the local store before starting services.",
                    command="ari init",
                )
            )
        if self._has_check(labels, "env_file", "warn"):
            actions.append(
                DoctorAction(
                    label="env_file",
                    detail="Create the Ubuntu env file and fill in the Telegram token, admin chat id, and provider settings.",
                    command=env_example,
                )
            )
        if self._has_check(labels, "env_data_dir", "warn"):
            actions.append(
                DoctorAction(
                    label="env_data_dir",
                    detail="Fix ARI_AGENT_DATA_DIR in the Ubuntu env file so it is an absolute home path, not a placeholder.",
                    command="sed -n '1,40p' {0}".format(self.config.linux_env_path),
                )
            )
        if self._has_check(labels, "telegram_token", "warn"):
            actions.append(
                DoctorAction(
                    label="telegram_connect",
                    detail="Connect Telegram now or later if you want the chat interface and always-on bot workflow.",
                    command="ari telegram-connect <bot-token> --admin-chat-id <chat-id> --auto-execute --background-worker",
                )
            )
        if not self._has_check(labels, "telegram_token", "warn") and (self._has_check(labels, "worker_activation", "warn") or self._has_check(labels, "execution_mode", "warn")):
            actions.append(
                DoctorAction(
                    label="background_worker_mode",
                    detail="Switch Telegram to queue-only background-worker mode for Ubuntu always-on runtime.",
                    command="ari telegram-connect <bot-token> --admin-chat-id <chat-id> --auto-execute --background-worker",
                )
            )
        if not self._has_check(labels, "telegram_token", "warn") and self._has_check(labels, "resume_jobs", "warn"):
            actions.append(
                DoctorAction(
                    label="single_recovery_owner",
                    detail="Disable Telegram-side job recovery so the worker and watchdog stay the single recovery path.",
                    command="ari telegram-connect <bot-token> --admin-chat-id <chat-id> --auto-execute --background-worker",
                )
            )
        if self._has_check(labels, "systemd_units", "warn"):
            actions.append(
                DoctorAction(
                    label="install_units",
                    detail="Install or refresh the user service files for Ubuntu.",
                    command="./deploy/ubuntu/install-alpha.sh",
                )
            )
        if self._has_check(labels, "linger", "warn"):
            actions.append(
                DoctorAction(
                    label="linger",
                    detail="Enable lingering so the user services stay alive after logout.",
                    command="sudo loginctl enable-linger $USER",
                )
            )
        if any(self._has_check(labels, service_name, "warn") for service_name in ("ari-telegram.service", "ari-worker.service", "ari-watchdog.service")):
            actions.append(
                DoctorAction(
                    label="restart_services",
                    detail="Reload user systemd and make sure the Ari services are enabled and running.",
                    command=systemd_reload,
                )
            )
        if self._has_check(labels, "providers", "warn"):
            actions.append(
                DoctorAction(
                    label="providers",
                    detail="Register at least one provider, for example a local Ollama model or a paid API model.",
                    command="ari provider-doctor",
                )
            )
        if any(self._has_check(labels, label, "warn") for label in ("pypdf", "python_docx", "tesseract", "pdftoppm")):
            actions.append(
                DoctorAction(
                    label="attachment_runtime",
                    detail="Install or refresh the document/OCR helpers used by Telegram attachment ingest.",
                    command="./deploy/ubuntu/install-alpha.sh",
                )
            )
        if self._has_check(labels, "active_jobs", "warn"):
            actions.append(
                DoctorAction(
                    label="stalled_runtime",
                    detail="Queued jobs exist without active execution. Check the worker and watchdog service state first.",
                    command=worker_status,
                )
            )

        deduped: List[DoctorAction] = []
        seen: set[str] = set()
        for action in actions:
            token = "{0}::{1}".format(action.label, action.command)
            if token in seen:
                continue
            seen.add(token)
            deduped.append(action)
        return deduped[:8]

    @staticmethod
    def _has_check(labels: dict, label: str, level: str) -> bool:
        item = labels.get(label)
        return bool(item and item.level == level)

    @staticmethod
    def _default_env_file_values(path: Path) -> dict[str, str]:
        if not path.exists():
            return {}
        values: dict[str, str] = {}
        try:
            for raw_line in path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip("\"'")
        except OSError:
            return {}
        return values

    @classmethod
    def _effective_string(cls, key: str, current: str, env_values: dict[str, str]) -> str:
        if os.getenv(key) is not None:
            value = os.getenv(key, "")
            return "" if cls._is_placeholder(value) else str(value).strip()
        if current and not cls._is_placeholder(current):
            return str(current).strip()
        fallback = str(env_values.get(key, "") or "").strip()
        return "" if cls._is_placeholder(fallback) else fallback

    @staticmethod
    def _effective_bool(key: str, current: bool, env_values: dict[str, str]) -> bool:
        if os.getenv(key) is not None:
            return str(os.getenv(key, "")).strip().lower() in {"1", "true", "yes"}
        if key in env_values:
            return str(env_values.get(key, "")).strip().lower() in {"1", "true", "yes"}
        return bool(current)

    @staticmethod
    def _is_placeholder(value: str) -> bool:
        stripped = str(value or "").strip()
        return stripped.startswith("REPLACE_WITH_") or stripped.startswith("__ARI_")

    @staticmethod
    def _has_unexpanded_home(value: str) -> bool:
        stripped = str(value or "").strip()
        return stripped.startswith("%h") or stripped.startswith("$HOME") or stripped.startswith("${HOME}") or stripped == "~" or stripped.startswith("~/")

    @staticmethod
    def _default_linger_enabled(username: str) -> bool:
        return Path("/var/lib/systemd/linger").joinpath(username).exists()

    @staticmethod
    def _default_module_available(module_name: str) -> bool:
        return importlib.util.find_spec(module_name) is not None

    @staticmethod
    def _default_systemctl_status(service_name: str) -> str:
        try:
            active = subprocess.run(
                ["systemctl", "--user", "is-active", service_name],
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError:
            return "unavailable"
        active_status = (active.stdout or active.stderr or "").strip().lower()
        if active.returncode == 0 and active_status == "active":
            return "active"
        enabled = subprocess.run(
            ["systemctl", "--user", "is-enabled", service_name],
            capture_output=True,
            text=True,
            check=False,
        )
        enabled_status = (enabled.stdout or enabled.stderr or "").strip().lower()
        if enabled.returncode == 0 and enabled_status == "enabled":
            return "enabled"
        if "inactive" in active_status or active_status == "failed":
            return "inactive"
        if "not-found" in active_status or "could not be found" in active_status or "no such file" in active_status:
            return "missing"
        return active_status or enabled_status or "unknown"
