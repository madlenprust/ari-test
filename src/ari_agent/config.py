from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .runtime import RuntimeConfigStore


@dataclass
class AgentConfig:
    workspace_root: Path
    data_dir: Path
    db_path: Path
    runtime_config_path: Path
    context_budget_chars: int = 6000
    short_memory_top_k: int = 5
    long_memory_top_k: int = 5
    knowledge_top_k: int = 5
    command_timeout_sec: int = 20
    planner_backend: str = "heuristic"
    working_language: str = "en"
    response_language: str = "user"
    knowledge_chunk_chars: int = 900
    knowledge_chunk_overlap: int = 120
    knowledge_query_mode: str = "mix"
    knowledge_backend: str = "local"
    lightrag_api_base: str = ""
    lightrag_api_key: str = ""
    lightrag_timeout_sec: int = 30
    telegram_bot_token: str = ""
    telegram_poll_timeout_sec: int = 25
    telegram_status_message: bool = True
    telegram_auto_execute: bool = False
    telegram_inline_execution: bool = True
    telegram_resume_jobs: bool = True
    telegram_admin_chat_id: str = ""
    autonomous_retry_limit: int = 3
    autonomous_retry_delay_sec: int = 300
    job_stale_after_sec: int = 180
    worker_poll_interval_sec: int = 10

    def runtime_store(self) -> RuntimeConfigStore:
        return RuntimeConfigStore(self.runtime_config_path)

    @property
    def linux_config_dir(self) -> Path:
        return Path.home() / ".config" / "ari-agent"

    @property
    def linux_env_path(self) -> Path:
        return self.linux_config_dir / "ari.env"

    @property
    def systemd_user_dir(self) -> Path:
        return Path.home() / ".config" / "systemd" / "user"

    @classmethod
    def from_env(cls, workspace_root: Optional[Path] = None) -> "AgentConfig":
        root = (workspace_root or Path.cwd()).resolve()
        data_dir = Path(os.getenv("ARI_AGENT_DATA_DIR", root / ".ari")).resolve()
        runtime_config_path = data_dir / "runtime.json"
        runtime_config = RuntimeConfigStore(runtime_config_path).load()
        telegram_config = runtime_config.get("telegram", {})
        return cls(
            workspace_root=root,
            data_dir=data_dir,
            db_path=data_dir / "agent.db",
            runtime_config_path=runtime_config_path,
            context_budget_chars=int(os.getenv("ARI_AGENT_CONTEXT_BUDGET", "6000")),
            short_memory_top_k=int(os.getenv("ARI_AGENT_SHORT_MEMORY_TOP_K", "5")),
            long_memory_top_k=int(os.getenv("ARI_AGENT_LONG_MEMORY_TOP_K", "5")),
            knowledge_top_k=int(os.getenv("ARI_AGENT_KNOWLEDGE_TOP_K", "5")),
            command_timeout_sec=int(os.getenv("ARI_AGENT_COMMAND_TIMEOUT_SEC", "20")),
            planner_backend=os.getenv("ARI_AGENT_PLANNER_BACKEND", "heuristic"),
            working_language=os.getenv("ARI_AGENT_WORKING_LANGUAGE", "en"),
            response_language=os.getenv("ARI_AGENT_RESPONSE_LANGUAGE", "user"),
            knowledge_chunk_chars=int(os.getenv("ARI_AGENT_KNOWLEDGE_CHUNK_CHARS", "900")),
            knowledge_chunk_overlap=int(os.getenv("ARI_AGENT_KNOWLEDGE_CHUNK_OVERLAP", "120")),
            knowledge_query_mode=os.getenv("ARI_AGENT_KNOWLEDGE_QUERY_MODE", "mix"),
            knowledge_backend=os.getenv("ARI_AGENT_KNOWLEDGE_BACKEND", "local"),
            lightrag_api_base=os.getenv("ARI_AGENT_LIGHTRAG_API_BASE", ""),
            lightrag_api_key=os.getenv("ARI_AGENT_LIGHTRAG_API_KEY", ""),
            lightrag_timeout_sec=int(os.getenv("ARI_AGENT_LIGHTRAG_TIMEOUT_SEC", "30")),
            telegram_bot_token=os.getenv(
                "ARI_TELEGRAM_BOT_TOKEN",
                str(telegram_config.get("bot_token", "")),
            ),
            telegram_poll_timeout_sec=int(
                os.getenv(
                    "ARI_TELEGRAM_POLL_TIMEOUT_SEC",
                    str(telegram_config.get("poll_timeout_sec", 25)),
                )
            ),
            telegram_status_message=os.getenv(
                "ARI_TELEGRAM_STATUS_MESSAGE",
                str(telegram_config.get("status_message", True)),
            ).lower()
            not in {"0", "false", "no"},
            telegram_auto_execute=os.getenv(
                "ARI_TELEGRAM_AUTO_EXECUTE",
                str(telegram_config.get("auto_execute", False)),
            ).lower()
            in {"1", "true", "yes"},
            telegram_inline_execution=os.getenv(
                "ARI_TELEGRAM_INLINE_EXECUTION",
                str(telegram_config.get("inline_execution", True)),
            ).lower()
            in {"1", "true", "yes"},
            telegram_resume_jobs=os.getenv(
                "ARI_TELEGRAM_RESUME_JOBS",
                str(telegram_config.get("resume_jobs", True)),
            ).lower()
            in {"1", "true", "yes"},
            telegram_admin_chat_id=os.getenv(
                "ARI_TELEGRAM_ADMIN_CHAT_ID",
                str(telegram_config.get("admin_chat_id", "")),
            ),
            autonomous_retry_limit=int(os.getenv("ARI_AGENT_AUTONOMOUS_RETRY_LIMIT", "3")),
            autonomous_retry_delay_sec=int(os.getenv("ARI_AGENT_AUTONOMOUS_RETRY_DELAY_SEC", "300")),
            job_stale_after_sec=int(os.getenv("ARI_AGENT_JOB_STALE_AFTER_SEC", "180")),
            worker_poll_interval_sec=int(os.getenv("ARI_AGENT_WORKER_POLL_INTERVAL_SEC", "10")),
        )
