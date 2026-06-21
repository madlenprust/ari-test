from __future__ import annotations

from dataclasses import dataclass
import re
import time
from typing import List, Optional

from .config import AgentConfig
from .context import ContextCompiler, ContextSnapshot
from .executor import ExecutionInterrupted, LinuxExecutor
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
from .language import WorkingLanguageProfile
from .lightrag import LightRAGClient, LightRAGProfile
from .llm import ProviderLLMClient
from .memory import MemoryStore
from .memory_policy import MemoryPolicy
from .provider_errors import ProviderErrorClassifier, ProviderErrorSignal
from .provider_registry import ProviderRegistry
from .provider_routing import AdaptiveThrottle, ModelProfile, ProviderProfile, ProviderRouter, TaskClassifier
from .models import BlockerInfo, ExecutionEvent, JobRecord, MemoryMoveSuggestion, PlanStep, TaskPlan, UpgradeProposal
from .planner import HeuristicPlanner, LLMPlanner
from .progress import ProgressEmitter
from .upgrade import UpgradeManager
from .verifier import CheapVerifier


@dataclass
class RunReport:
    session_id: str
    plan: TaskPlan
    context: ContextSnapshot
    events: List[ExecutionEvent]
    upgrades: List[UpgradeProposal]
    promoted_memories: int = 0
    final_status: str = "completed"
    need_user_reason: str = ""
    need_user_step_title: str = ""
    blocker_info: Optional[BlockerInfo] = None
    attempt_count: int = 0
    retry_count: int = 0
    rethink_count: int = 0


class AriAgent:
    AUTO_FACT_PATTERNS = (
        re.compile(
            r"^\s*(?:my|our)\s+(?P<key>[a-z0-9][a-z0-9 _/\-]{1,40}?)\s*(?:is|=|:|-)\s*(?P<value>.+?)\s*$",
            re.IGNORECASE,
        ),
        re.compile(
            r"^\s*(?:мой|моя|мои|мо[её]|наш|наша|наше)\s+(?P<key>[a-zа-я0-9][a-zа-я0-9 _/\-]{1,40}?)\s*(?:это|=|:|-|—)\s*(?P<value>.+?)\s*$",
            re.IGNORECASE,
        ),
        re.compile(
            r"^\s*у\s+нас\s+(?P<key>[a-zа-я0-9][a-zа-я0-9 _/\-]{1,40}?)\s*(?:это|=|:|-|—)\s*(?P<value>.+?)\s*$",
            re.IGNORECASE,
        ),
        re.compile(
            r"^\s*we use\s+(?P<value>[a-z0-9@._/\- ][a-z0-9@._/\- ]{0,80}?)\s+for\s+(?P<key>[a-z0-9][a-z0-9 _/\-]{1,40}?)\s*$",
            re.IGNORECASE,
        ),
        re.compile(
            r"^\s*мы\s+используем\s+(?P<value>[a-zа-я0-9@._/\- ][a-zа-я0-9@._/\- ]{0,80}?)\s+для\s+(?P<key>[a-zа-я0-9][a-zа-я0-9 _/\-]{1,40}?)\s*$",
            re.IGNORECASE,
        ),
    )
    AUTO_FACT_BLOCKED_PREFIXES = (
        "/",
        "http://",
        "https://",
        "1.",
        "2.",
        "3.",
        "- ",
        "* ",
        "go",
    )
    AUTO_FACT_BLOCKED_KEY_TERMS = (
        "step",
        "plan",
        "task",
        "question",
        "problem",
        "issue",
        "ошибка",
        "шаг",
        "план",
        "задача",
        "проблема",
    )
    AUTO_FACT_SENSITIVE_KEY_TERMS = (
        "api key",
        "token",
        "secret",
        "password",
        "passphrase",
        "cookie",
        "otp",
        "2fa",
        "private key",
        "bot token",
        "ключ",
        "секрет",
        "пароль",
        "куки",
    )
    USER_REQUIRED_TERMS = (
        "api key",
        "access token",
        "refresh token",
        "bot token",
        "secret",
        "client secret",
        "private key",
        "ssh key",
        "password",
        "passphrase",
        "credentials",
        "credential",
        "cookie",
        "session cookie",
        "chat id",
        "account id",
        "user id",
        "otp",
        "2fa",
        "two-factor",
        "verification code",
        "sms code",
        "captcha",
        "approval",
        "login",
        "invite",
        "ключ",
        "токен",
        "секрет",
        "пароль",
        "учетные данные",
        "креды",
        "куки",
        "chat id",
        "код подтверждения",
        "смс код",
        "капча",
        "подтверждение",
        "логин",
    )
    USER_REQUIREMENT_CUES = (
        "provide",
        "send",
        "give",
        "share",
        "enter",
        "specify",
        "set",
        "fill",
        "paste",
        "need from user",
        "user action required",
        "required from user",
        "missing",
        "not set",
        "must be set",
        "is required",
        "please provide",
        "cannot proceed without",
        "пришли",
        "дай",
        "предостав",
        "укажи",
        "введи",
        "заполни",
        "нужен пользователь",
        "нужно от пользователя",
        "не хватает",
        "отсутствует",
        "не задан",
        "обязателен",
        "без этого нельзя",
    )
    USER_ACTION_ONLY_PATTERNS = (
        "authorize in browser",
        "complete login",
        "approve access",
        "scan qr",
        "solve captcha",
        "подтверди вход",
        "авторизуйся",
        "подтверди доступ",
        "сканируй qr",
        "реши captcha",
        "реши капчу",
    )
    RETRYABLE_FAILURE_HINTS = (
        "timeout",
        "temporary",
        "overload",
        "429",
        "rate limit",
        "tokens per minute",
        "allowlist",
        "rejected by safety policy",
    )

    def __init__(self, config: AgentConfig, sleep_fn=None) -> None:
        self.config = config
        self.sleep_fn = sleep_fn or time.sleep
        self.language = WorkingLanguageProfile(
            working_language=config.working_language,
            response_language=config.response_language,
        )
        self.lightrag_profile = LightRAGProfile(
            default_mode=config.knowledge_query_mode,
            backend=config.knowledge_backend,
            api_base=config.lightrag_api_base,
            api_key=config.lightrag_api_key,
            timeout_sec=config.lightrag_timeout_sec,
        )
        self.lightrag_client = LightRAGClient(self.lightrag_profile) if self.lightrag_profile.uses_remote() else None
        self.store = MemoryStore(
            config.db_path,
            lightrag_profile=self.lightrag_profile,
            lightrag_client=self.lightrag_client,
        )
        self.provider_registry = ProviderRegistry(config.runtime_store())
        self.task_classifier = TaskClassifier()
        self.provider_router = ProviderRouter()
        self.adaptive_throttle = AdaptiveThrottle()
        self.provider_error_classifier = ProviderErrorClassifier()
        self.memory_policy = MemoryPolicy()
        self.heuristic_planner = HeuristicPlanner()
        self.llm_client = ProviderLLMClient()
        self.planner = self._build_planner()
        self.context = ContextCompiler(
            self.store,
            budget_chars=config.context_budget_chars,
            language_profile=self.language,
        )
        self.executor = LinuxExecutor(config.workspace_root, timeout_sec=config.command_timeout_sec)
        self._active_interrupt_job_id: str = ""
        self.verifier = CheapVerifier()
        self.upgrade_manager = UpgradeManager(self.store)

    def initialize(self) -> None:
        self.store.initialize()

    def remember(self, text: str, kind: str = "episodic") -> None:
        self.store.remember(text=text, kind=kind)

    def add_provider(
        self,
        name: str,
        kind: str,
        model_name: str,
        local: bool = False,
        paid: bool = False,
        reasoning_level: str = "medium",
        quality: float = 0.5,
        speed: float = 0.5,
        cost_tier: str = "cheap",
        rpm_limit: int = 0,
        tpm_limit: int = 0,
        min_interval_sec: float = 0.0,
        priority: int = 50,
        api_base: str = "",
        api_key_env: str = "",
    ) -> None:
        provider = self.provider_registry.get_provider(name) or ProviderProfile(
            name=name,
            kind=kind,
            local=local,
            paid=paid,
            priority=priority,
            api_base=api_base,
            api_key_env=api_key_env,
            models=[],
        )
        provider.kind = kind
        provider.local = local
        provider.paid = paid
        provider.priority = priority
        provider.enabled = True
        provider.api_base = api_base or provider.api_base
        provider.api_key_env = api_key_env or provider.api_key_env
        provider.models = [item for item in provider.models if item.name != model_name]
        provider.models.append(
            ModelProfile(
                name=model_name,
                reasoning_level=reasoning_level,
                local=local,
                paid=paid,
                quality=quality,
                speed=speed,
                cost_tier=cost_tier,
                rpm_limit=rpm_limit,
                tpm_limit=tpm_limit,
                rate_limit=self._rate_limit_from_limits(rpm_limit, min_interval_sec),
            )
        )
        self.provider_registry.save_provider(provider)

    def list_providers(self) -> List[ProviderProfile]:
        return self.provider_registry.list_providers()

    def _build_planner(self):
        backend = self.config.planner_backend.strip().lower()
        if backend == "heuristic":
            return self.heuristic_planner
        if backend in {"llm", "auto"}:
            return LLMPlanner(
                provider_registry=self.provider_registry,
                provider_router=self.provider_router,
                task_classifier=self.task_classifier,
                language_profile=self.language,
                llm_client=self.llm_client,
                fallback=self.heuristic_planner,
                report_request=self.report_provider_request,
                report_success=self.report_provider_success,
                report_error=self.report_provider_error,
                sleep_fn=self.sleep_fn,
            )
        return self.heuristic_planner

    def choose_provider_for_task(self, task: str):
        task_profile = self.task_classifier.classify(task)
        complexity_override = self.provider_registry.get_task_override(task_profile.complexity)
        primary_override = self.provider_registry.get_task_override("primary")
        override = complexity_override or primary_override
        force_preferred = bool(primary_override and not complexity_override)
        override_reason = "primary override" if force_preferred else "simple-task override"
        return self.provider_router.choose_with_override(
            self.provider_registry.list_providers(),
            task_profile,
            preferred_provider_model=override,
            force_preferred=force_preferred,
            override_reason=override_reason,
        )

    def set_simple_task_model(self, provider_name: str, model_name: str) -> None:
        self.provider_registry.set_task_override("simple", provider_name, model_name)

    def clear_simple_task_model(self) -> None:
        self.provider_registry.clear_task_override("simple")

    def set_primary_model(self, provider_name: str, model_name: str) -> None:
        self.provider_registry.set_task_override("primary", provider_name, model_name)

    def clear_primary_model(self) -> None:
        self.provider_registry.clear_task_override("primary")

    def remove_provider(self, provider_name: str) -> bool:
        return self.provider_registry.delete_provider(provider_name)

    def remove_provider_model(self, provider_name: str, model_name: str) -> bool:
        return self.provider_registry.delete_model(provider_name, model_name)

    def set_provider_enabled(self, provider_name: str, enabled: bool) -> bool:
        return self.provider_registry.set_provider_enabled(provider_name, enabled)

    def list_task_model_overrides(self) -> dict:
        return self.provider_registry.list_task_overrides()

    def report_provider_request(self, provider_name: str, model_name: str) -> None:
        provider = self.provider_registry.get_provider(provider_name)
        if not provider:
            return
        for model in provider.models:
            if model.name == model_name:
                self.adaptive_throttle.on_request(model)
                self.provider_registry.save_provider(provider)
                return

    def report_provider_success(self, provider_name: str, model_name: str) -> None:
        provider = self.provider_registry.get_provider(provider_name)
        if not provider:
            return
        for model in provider.models:
            if model.name == model_name:
                self.adaptive_throttle.on_success(model)
                self.provider_registry.save_provider(provider)
                return

    def report_provider_error(
        self,
        provider_name: str,
        model_name: str,
        message: str = "",
        status_code: int = 0,
        error_code: str = "",
        retry_after_sec: float = 0.0,
    ) -> Optional[str]:
        provider = self.provider_registry.get_provider(provider_name)
        if not provider:
            return None
        for model in provider.models:
            if model.name == model_name:
                classification = self.provider_error_classifier.classify(
                    ProviderErrorSignal(
                        message=message,
                        status_code=status_code,
                        error_code=error_code,
                        retry_after_sec=retry_after_sec,
                        provider_name=provider.name,
                        provider_kind=provider.kind,
                        model_name=model.name,
                    )
                )
                if classification.should_cooldown:
                    self.adaptive_throttle.on_limit_hit(
                        model,
                        retry_after_sec=classification.retry_after_sec,
                        learn_interval=classification.should_learn_interval,
                        error_category=classification.category,
                    )
                self.provider_registry.save_provider(provider)
                if classification.should_learn_interval:
                    lesson = (
                        "Provider pacing learned for {0}/{1}: after {2}, wait at least {3:.1f}s between requests.".format(
                            provider_name,
                            model_name,
                            classification.category,
                            max(model.rate_limit.learned_interval_sec, model.rate_limit.min_interval_sec),
                        )
                    )
                    self.store.remember_long_term(
                        text=lesson,
                        kind="semantic",
                        metadata={
                            "topic": "provider-pacing",
                            "provider": provider_name,
                            "model": model_name,
                            "error_category": classification.category,
                        },
                    )
                return classification.category
        return None

    def remember_this(self, text: str, title: str = "Manual memory", source: str = "manual") -> int:
        return self.store.remember_knowledge(
            text=text,
            title=title,
            source=source,
            metadata={"manual": True, "pinned_by_user": True},
        )

    def remember_lesson(
        self,
        topic: str,
        do_steps: List[str],
        avoid_steps: List[str],
        summary: str = "",
        source: str = "manual-lesson",
    ) -> int:
        clean_do = [step.strip() for step in do_steps if step.strip()]
        clean_avoid = [step.strip() for step in avoid_steps if step.strip()]
        lesson_summary = summary.strip() or "Reusable lesson for {0}".format(topic.strip())
        if clean_do:
            self.store.remember_long_term(
                text="{0} - DO: {1}".format(topic.strip(), "; ".join(clean_do[:4])),
                kind="semantic",
                metadata={"topic": topic.strip().lower(), "lesson_role": "do", "salience": 0.9},
            )
        if clean_avoid:
            self.store.remember_long_term(
                text="{0} - AVOID: {1}".format(topic.strip(), "; ".join(clean_avoid[:4])),
                kind="semantic",
                metadata={"topic": topic.strip().lower(), "lesson_role": "avoid", "salience": 0.9},
            )
        return self.store.remember_lesson(
            topic=topic,
            summary=lesson_summary,
            do_steps=clean_do,
            avoid_steps=clean_avoid,
            source=source,
            metadata={"pinned_by_user": True, "topic": topic.strip().lower()},
        )

    def start_session(self, task: str) -> str:
        return self.store.create_session(
            task=task,
            metadata={
                "working_language": self.config.working_language,
                "response_language": self.config.response_language,
                "source_language": self.language.detect_language(task),
            },
        )

    def remember_session(self, session_id: str, text: str) -> None:
        self.store.append_session_note(session_id, text, metadata={"kind": "working_note"})

    def remember_fact(self, key: str, value: str, source: str = "manual", metadata: Optional[dict] = None) -> None:
        self.store.upsert_fact(
            key=key,
            value=value,
            metadata={"source": source, **(metadata or {})},
        )

    def extract_fact_candidates(self, text: str) -> List[tuple[str, str]]:
        candidates: List[tuple[str, str]] = []
        for raw_line in text.splitlines():
            line = " ".join(raw_line.strip().split())
            if not line or self._should_skip_fact_line(line):
                continue
            for pattern in self.AUTO_FACT_PATTERNS:
                matched = pattern.match(line)
                if not matched:
                    continue
                key = self._cleanup_fact_fragment(matched.group("key"))
                value = self._cleanup_fact_fragment(matched.group("value"))
                if not self._is_safe_fact_candidate(key, value):
                    break
                candidates.append((key, value))
                break
        deduped: List[tuple[str, str]] = []
        seen: set[str] = set()
        for key, value in candidates:
            token = "{0}::{1}".format(key.lower(), value.lower())
            if token in seen:
                continue
            seen.add(token)
            deduped.append((key, value))
        return deduped[:6]

    def auto_remember_facts_from_text(
        self,
        text: str,
        source: str = "user-message",
        metadata: Optional[dict] = None,
    ) -> int:
        remembered = 0
        for key, value in self.extract_fact_candidates(text):
            self.remember_fact(
                key,
                value,
                source=source,
                metadata={"auto_captured": True, **(metadata or {})},
            )
            remembered += 1
        return remembered

    def close_session(self, session_id: str, outcome_summary: str, facts: Optional[List[str]] = None) -> int:
        notes = self.store.list_session_notes(session_id)
        resolution = self.memory_policy.resolve_session(notes, outcome_summary=outcome_summary)
        if not facts:
            facts = resolution.distilled_facts
        for candidate in resolution.archive_candidates:
            self.remember_this(
                candidate,
                title="Session archive",
                source="session:{0}".format(session_id),
            )
        if resolution.successful_patterns or resolution.avoid_patterns:
            topic = self._topic_from_session(session_id, fallback=outcome_summary)
            self.remember_lesson(
                topic=topic,
                do_steps=resolution.successful_patterns,
                avoid_steps=resolution.avoid_patterns,
                summary=resolution.outcome_summary,
                source="session:{0}".format(session_id),
            )
        promoted = self.store.close_session(
            session_id,
            outcome_summary=outcome_summary,
            distilled_facts=facts or [],
            metadata={"working_language": self.config.working_language},
        )
        self._sync_fact_memory(
            session_id=session_id,
            facts=facts or [],
            outcome_summary=resolution.outcome_summary,
        )
        return len(promoted)

    def flush_session(self, session_id: str, outcome_summary: str = "") -> tuple[int, str, bool]:
        remaining_notes = self.store.session_note_count(session_id)
        task = self.store.get_session_task(session_id).strip()
        summary = outcome_summary.strip() or task or "Session flushed manually."
        if remaining_notes <= 0:
            return 0, summary, False
        promoted = self.close_session(session_id, summary)
        return promoted, summary, True

    def _store_compact_summary(
        self,
        session_id: str,
        task: str,
        plan: TaskPlan,
        events: List[ExecutionEvent],
        final_status: str,
        need_user_reason: str = "",
        need_user_step_title: str = "",
    ) -> None:
        summary_text = self._build_compact_summary(
            task=task,
            plan=plan,
            events=events,
            final_status=final_status,
            need_user_reason=need_user_reason,
            need_user_step_title=need_user_step_title,
        )
        self.store.append_session_note(
            session_id,
            summary_text,
            metadata={
                "kind": "compact_summary",
                "language": "en",
                "internal_only": True,
                "final_status": final_status,
            },
        )

    def _build_compact_summary(
        self,
        task: str,
        plan: TaskPlan,
        events: List[ExecutionEvent],
        final_status: str,
        need_user_reason: str = "",
        need_user_step_title: str = "",
    ) -> str:
        verified = [event for event in events if event.status == "verified"]
        failed = [event for event in events if event.status == "failed"]
        planned = [event for event in events if event.status == "planned"]
        key_points: List[str] = []
        for event in verified[:2]:
            key_points.append(self._compact_observation(event.observation, prefix="done"))
        for event in failed[:1]:
            key_points.append(self._compact_observation(event.observation, prefix="failed"))

        next_action = "wait for next task"
        if final_status == "need_user":
            next_action = "ask user for missing data or action and resume from blocked step"
        elif failed and not verified:
            next_action = "review failed path before expanding context"
        elif verified:
            next_action = "reuse verified path if a similar task appears"

        lines = [
            "TASK: {0}".format(self._limit_text(task, 140)),
            "PLAN: {0}".format(self._limit_text(plan.summary or task, 140)),
            "STATUS: {0}".format(final_status),
        ]
        if verified:
            lines.append("DONE: {0}".format("; ".join(key_points[:2]) or "verified path captured"))
        elif planned:
            lines.append("DONE: planning only")
        if failed:
            lines.append("ISSUE: {0}".format(self._compact_observation(failed[-1].observation, prefix="last failure")))
        if need_user_step_title:
            lines.append("BLOCKED STEP: {0}".format(self._limit_text(need_user_step_title, 80)))
        if need_user_reason:
            lines.append("NEED USER: {0}".format(self._limit_text(need_user_reason, 180)))
        lines.append("NEXT: {0}".format(next_action))
        return "\n".join(lines)

    @staticmethod
    def _limit_text(text: str, limit: int = 160) -> str:
        clean = " ".join(text.strip().split())
        if len(clean) <= limit:
            return clean
        return clean[: max(0, limit - 3)] + "..."

    def _compact_observation(self, text: str, prefix: str = "") -> str:
        clean = " ".join(text.strip().split())
        clean = clean.replace("stdout:", "").replace("execution error:", "error:")
        clean = self._limit_text(clean, 120)
        if prefix:
            return "{0}: {1}".format(prefix, clean)
        return clean

    def review_memory_policy(self, session_id: Optional[str] = None) -> List[MemoryMoveSuggestion]:
        suggestions: List[MemoryMoveSuggestion] = []
        if session_id:
            notes = self.store.list_session_notes(session_id)
            resolution = self.memory_policy.resolve_session(notes)
            if resolution.flush_ready:
                suggestions.append(
                    MemoryMoveSuggestion(
                        source_layer="short-term",
                        target_layer="long-term",
                        action="promote",
                        reason="Session is mature enough to flush: {0}.".format(
                            "; ".join(resolution.maturity_reasons[:3]) or "distilled notes are ready"
                        ),
                        text=resolution.outcome_summary,
                        priority=max(0.5, resolution.maturity_score + (0.05 * len(resolution.distilled_facts))),
                    )
                )
            if resolution.archive_candidates:
                suggestions.append(
                    MemoryMoveSuggestion(
                        source_layer="short-term",
                        target_layer="knowledge",
                        action="archive",
                        reason="Session contains bulky or pinned notes better stored as indexed knowledge.",
                        text=resolution.archive_candidates[0],
                        priority=max(0.3, float(len(resolution.archive_candidates)) * 0.18 + resolution.maturity_score),
                    )
                )
        records = self.store.list_long_term_memories(limit=200)
        topic_density = self.memory_policy.summarize_topic_density(records)
        for record in records:
            topic = str(record.metadata.get("topic", "")).strip().lower()
            if topic:
                record.metadata["topic_density"] = topic_density.get(topic, 0)
        suggestions.extend(self.memory_policy.review_long_term(records))
        suggestions.sort(key=lambda item: item.priority, reverse=True)
        return suggestions

    def archive_long_term_memory(self, memory_id: str, title: str = "") -> int:
        return self.store.archive_long_term_memory(
            memory_id,
            title=title or None,
            source="long-term",
            metadata={"archived_by": "manual"},
        )

    def apply_memory_policy(self, session_id: Optional[str] = None, archive_limit: int = 3) -> List[str]:
        applied: List[str] = []
        suggestions = self.review_memory_policy(session_id=session_id)
        short_term_promotion = next(
            (
                suggestion
                for suggestion in suggestions
                if suggestion.source_layer == "short-term" and suggestion.target_layer == "long-term"
            ),
            None,
        )
        if session_id and short_term_promotion and short_term_promotion.priority >= self.memory_policy.FLUSH_READY_THRESHOLD:
            promoted, summary, flushed = self.flush_session(session_id)
            if flushed:
                applied.append("flushed session {0} into long-term ({1} records)".format(session_id, promoted))
                if summary:
                    applied.append("session summary: {0}".format(summary))
        archives_done = 0
        for suggestion in suggestions:
            if suggestion.source_layer == "long-term" and suggestion.target_layer == "knowledge":
                if suggestion.priority < 0.85 or not suggestion.record_id:
                    continue
                self.archive_long_term_memory(suggestion.record_id)
                applied.append("archived {0}".format(suggestion.record_id))
                archives_done += 1
                if archives_done >= archive_limit:
                    break
        return applied

    def ingest_document(self, title: str, content: str, source: str = "") -> int:
        return self.store.ingest_document(
            title=title,
            content=content,
            source=source,
            chunk_chars=self.config.knowledge_chunk_chars,
            overlap=self.config.knowledge_chunk_overlap,
        )

    def recall(self, query: str, limit: int = 5, session_id: Optional[str] = None) -> List[str]:
        bundle = self.store.recall_hierarchy(
            self.language.prepare_internal_task(query),
            session_id=session_id,
            short_limit=limit,
            long_limit=limit,
            knowledge_limit=limit,
            knowledge_mode=self.config.knowledge_query_mode,
        )
        candidates: List[tuple[float, str]] = []
        for note in bundle.session_notes:
            candidates.append((note.score + 0.18, "{0:.2f} [short] {1}".format(note.score, note.text)))
        for fact in bundle.fact_records:
            candidates.append((fact.score + 0.22, "{0:.2f} [fact:{1}] {2}".format(fact.score, fact.key, fact.value)))
        for memory in bundle.long_term_memories:
            candidates.append(
                (memory.score + 0.10, "{0:.2f} [long:{1}] {2}".format(memory.score, memory.kind, memory.text))
            )
        for chunk in bundle.knowledge_chunks:
            candidates.append(
                (chunk.score + 0.14, "{0:.2f} [knowledge:{1}] {2}".format(chunk.score, chunk.title, chunk.text))
            )
        candidates.sort(key=lambda item: item[0], reverse=True)
        return [line for _, line in candidates[:limit]]

    def _sync_fact_memory(self, session_id: str, facts: List[str], outcome_summary: str = "") -> None:
        parsed_pairs = []
        for fact in facts:
            pair = self._parse_fact_pair(fact)
            if pair:
                parsed_pairs.append(pair)
        outcome_pair = self._parse_fact_pair(outcome_summary)
        if outcome_pair:
            parsed_pairs.append(outcome_pair)
        for key, value in parsed_pairs[:12]:
            self.store.upsert_fact(
                key=key,
                value=value,
                metadata={"session_id": session_id, "source": "session-resolution"},
            )

    @staticmethod
    def _parse_fact_pair(text: str) -> Optional[tuple[str, str]]:
        cleaned = " ".join(text.strip().split())
        if ":" not in cleaned:
            return None
        key, value = cleaned.split(":", 1)
        key = key.strip()
        value = value.strip()
        blocked_prefixes = {
            "step",
            "task",
            "plan",
            "status",
            "done",
            "issue",
            "next",
            "blocked step",
            "need user",
            "failure pattern",
            "user dependency",
            "resolved session outcome",
        }
        if not key or not value:
            return None
        if len(key) > 48:
            return None
        if key.strip().lower().startswith("step "):
            return None
        if key.strip().lower() in blocked_prefixes:
            return None
        return key, value

    @classmethod
    def _should_skip_fact_line(cls, line: str) -> bool:
        lowered = line.lower()
        if "?" in line:
            return True
        if any(lowered.startswith(prefix) for prefix in cls.AUTO_FACT_BLOCKED_PREFIXES):
            return True
        if len(line) > 180:
            return True
        if any(marker in lowered for marker in ("надо", "нужно", "please", "should", "try ", "попробуй", "сделай")):
            return True
        return False

    @staticmethod
    def _cleanup_fact_fragment(text: str) -> str:
        cleaned = " ".join(text.strip().strip(".,;!\"'()[]{}").split())
        cleaned = cleaned.replace(" — ", " ")
        cleaned = cleaned.replace(" - ", " ")
        return cleaned

    @classmethod
    def _is_safe_fact_candidate(cls, key: str, value: str) -> bool:
        key_lower = key.lower()
        value_lower = value.lower()
        if not key or not value:
            return False
        if len(key) > 48 or len(value) > 120:
            return False
        if any(term in key_lower for term in cls.AUTO_FACT_BLOCKED_KEY_TERMS):
            return False
        if any(term in key_lower for term in cls.AUTO_FACT_SENSITIVE_KEY_TERMS):
            return False
        if any(marker in value_lower for marker in ("http://", "https://")):
            return False
        if any(marker in value_lower for marker in (" then ", " потом ", " after ", " чтобы ")):
            return False
        if sum(1 for ch in value if ch in "/\\") > 2:
            return False
        if len(value.split()) > 12:
            return False
        if re.fullmatch(r"[A-Za-z0-9_\-]{24,}", value):
            return False
        return True

    def run(
        self,
        task: str,
        execute: bool = False,
        session_id: Optional[str] = None,
        resolve: bool = False,
        progress_emitter: Optional[ProgressEmitter] = None,
        job_metadata: Optional[dict] = None,
    ) -> RunReport:
        job = self.create_job(task, session_id=session_id, metadata=job_metadata)
        return self.execute_job(
            job.id,
            execute=execute,
            resolve=resolve,
            progress_emitter=progress_emitter,
        )

    def create_job(self, task: str, session_id: Optional[str] = None, metadata: Optional[dict] = None) -> JobRecord:
        active_session_id = session_id or self.start_session(task)
        plan = self.planner.create_plan(task)
        self.store.append_session_note(
            active_session_id,
            "Task accepted: {0}".format(plan.summary),
            metadata={"type": "task_summary"},
        )
        return self.store.create_job(
            task=task,
            summary=plan.summary,
            session_id=active_session_id,
            steps=plan.steps,
            metadata=metadata or {},
        )

    def latest_job(self, source: str = "", chat_id: int = 0) -> Optional[JobRecord]:
        for job in self.store.list_jobs(limit=100):
            if source and str(job.metadata.get("source", "")) != source:
                continue
            if chat_id and int(job.metadata.get("chat_id", 0) or 0) != int(chat_id):
                continue
            return job
        return None

    def list_jobs(self, source: str = "", chat_id: int = 0, limit: int = 10) -> List[JobRecord]:
        matched: List[JobRecord] = []
        for job in self.store.list_jobs(limit=100):
            if source and str(job.metadata.get("source", "")) != source:
                continue
            if chat_id and int(job.metadata.get("chat_id", 0) or 0) != int(chat_id):
                continue
            matched.append(job)
            if len(matched) >= limit:
                break
        return matched

    def find_job(self, job_ref: str, source: str = "", chat_id: int = 0) -> Optional[JobRecord]:
        ref = str(job_ref).strip()
        if not ref:
            return None
        exact = self.store.get_job(ref)
        if exact:
            if source and str(exact.metadata.get("source", "")) != source:
                return None
            if chat_id and int(exact.metadata.get("chat_id", 0) or 0) != int(chat_id):
                return None
            return exact
        candidates = []
        for job in self.list_jobs(source=source, chat_id=chat_id, limit=100):
            if str(job.id).startswith(ref):
                candidates.append(job)
        if len(candidates) == 1:
            return candidates[0]
        return None

    def pause_job(self, job_id: str) -> Optional[JobRecord]:
        job = self.store.get_job(job_id)
        if not job or job.status in {JOB_STATUS_DONE, JOB_STATUS_STOPPED}:
            return job
        metadata = dict(job.metadata)
        metadata["control_signal"] = "pause"
        metadata["control_updated_at"] = time.time()
        next_status = JOB_STATUS_PAUSED if job.status in {JOB_STATUS_QUEUED, JOB_STATUS_RETRY_WAIT, JOB_STATUS_NEED_USER} else job.status
        self.store.update_job(
            job_id,
            status=next_status,
            metadata=metadata,
            touch_heartbeat=True,
        )
        return self.store.get_job(job_id)

    def resume_job(self, job_id: str) -> Optional[JobRecord]:
        job = self.store.get_job(job_id)
        if not job:
            return None
        metadata = dict(job.metadata)
        metadata.pop("control_signal", None)
        metadata["control_updated_at"] = time.time()
        next_status = JOB_STATUS_QUEUED if job.status in {JOB_STATUS_PAUSED, JOB_STATUS_STOPPED, JOB_STATUS_NEED_USER} else job.status
        self.store.update_job(
            job_id,
            status=next_status,
            need_user_reason="" if next_status == JOB_STATUS_QUEUED else job.need_user_reason,
            metadata=metadata,
            touch_heartbeat=True,
        )
        return self.store.get_job(job_id)

    def stop_job(self, job_id: str) -> Optional[JobRecord]:
        job = self.store.get_job(job_id)
        if not job:
            return None
        metadata = dict(job.metadata)
        metadata["control_signal"] = "stop"
        metadata["control_updated_at"] = time.time()
        next_status = JOB_STATUS_STOPPED if job.status in {JOB_STATUS_QUEUED, JOB_STATUS_RETRY_WAIT, JOB_STATUS_NEED_USER, JOB_STATUS_PAUSED} else job.status
        self.store.update_job(
            job_id,
            status=next_status,
            metadata=metadata,
            touch_heartbeat=True,
        )
        return self.store.get_job(job_id)

    def get_blocker_info(self, job: JobRecord) -> Optional[BlockerInfo]:
        raw = job.metadata.get("need_user")
        if not isinstance(raw, dict):
            return None
        return BlockerInfo(
            category=str(raw.get("category", "")),
            missing=str(raw.get("missing", "")),
            why_needed=str(raw.get("why_needed", "")),
            blocked_step=str(raw.get("blocked_step", "")),
            what_to_send=str(raw.get("what_to_send", "")),
            resume_hint=str(raw.get("resume_hint", "")),
            detail=str(raw.get("detail", "")),
        )

    def job_status_snapshot(self, job: JobRecord) -> dict:
        blocker = self.get_blocker_info(job)
        progress_state = self._job_progress_state(job)
        steps = self.store.list_job_steps(job.id)
        current_step_title = ""
        if 0 <= job.current_step_index < len(steps):
            current_step_title = steps[job.current_step_index].title
        elif steps and job.current_step_index >= len(steps):
            current_step_title = steps[-1].title
        now = time.time()
        heartbeat_age_sec = round(max(0.0, now - float(job.last_heartbeat_at)), 1) if job.last_heartbeat_at else None
        next_retry_in_sec = round(max(0.0, float(job.next_retry_at) - now), 1) if job.next_retry_at else 0.0
        liveness = "idle"
        if job.status in {JOB_STATUS_RUNNING, JOB_STATUS_RETHINKING}:
            if heartbeat_age_sec is not None and heartbeat_age_sec > float(self.config.job_stale_after_sec):
                liveness = "stale"
            else:
                liveness = "alive"
        elif job.status == JOB_STATUS_RETRY_WAIT:
            liveness = "cooldown"
        return {
            "job_id": job.id,
            "task": job.task,
            "summary": job.summary,
            "status": job.status,
            "current_step_index": job.current_step_index,
            "current_step_title": current_step_title,
            "progress_phase": progress_state.get("phase", ""),
            "progress_detail": progress_state.get("detail", ""),
            "progress_updated_at": progress_state.get("updated_at", 0.0),
            "attempt_count": job.attempt_count,
            "retry_count": job.retry_count,
            "rethink_count": job.rethink_count,
            "last_heartbeat_at": job.last_heartbeat_at,
            "heartbeat_age_sec": heartbeat_age_sec,
            "stale_after_sec": self.config.job_stale_after_sec,
            "liveness": liveness,
            "next_retry_at": job.next_retry_at,
            "next_retry_in_sec": next_retry_in_sec,
            "need_user_reason": job.need_user_reason,
            "blocker": blocker,
        }

    def execute_job(
        self,
        job_id: str,
        execute: bool = False,
        resolve: bool = False,
        progress_emitter: Optional[ProgressEmitter] = None,
    ) -> RunReport:
        job = self.store.get_job(job_id)
        if not job:
            raise ValueError("Job not found: {0}".format(job_id))
        downstream_progress = progress_emitter or ProgressEmitter()

        def _handle_progress_event(event) -> None:
            self._set_job_progress(job_id, event.phase, event.detail)
            if downstream_progress.callback:
                downstream_progress.callback(event)

        progress = ProgressEmitter(callback=_handle_progress_event)
        steps = self.store.list_job_steps(job.id)
        plan = TaskPlan(
            task=job.task,
            summary=job.summary,
            steps=[
                PlanStep(
                    id=item.step_id,
                    title=item.title,
                    objective=item.objective,
                    command=item.command,
                    verification_hint=item.verification_hint,
                )
                for item in steps
            ],
        )
        active_session_id = job.session_id
        progress.emit("planning", "opening session")
        self.store.update_job(job.id, status=JOB_STATUS_RUNNING, touch_heartbeat=True)
        progress.emit("memory", "collecting context")
        context = self.context.compile(
            plan,
            session_id=active_session_id,
            knowledge_mode=self.config.knowledge_query_mode,
        )

        events: List[ExecutionEvent] = []
        final_status = "completed"
        need_user_reason = job.need_user_reason
        need_user_step_title = ""
        blocker_info = self.get_blocker_info(job)
        start_index = max(0, min(job.current_step_index, len(plan.steps)))
        for step_index in range(start_index, len(plan.steps)):
            refreshed_job = self.store.get_job(job.id) or job
            control_signal = str(refreshed_job.metadata.get("control_signal", "")).strip().lower()
            if refreshed_job.status == JOB_STATUS_PAUSED or control_signal == "pause":
                final_status = "paused"
                break
            if refreshed_job.status == JOB_STATUS_STOPPED or control_signal == "stop":
                final_status = "stopped"
                break
            step = plan.steps[step_index]
            self.store.update_job(
                job.id,
                status=JOB_STATUS_RUNNING,
                current_step_index=step_index,
                touch_heartbeat=True,
            )
            preflight_need_user = self._detect_need_user_before_step(job.task, step)
            if preflight_need_user:
                need_user_event = self.store.record_event(
                    task=job.task,
                    step_id=step.id,
                    status="need_user",
                    observation=preflight_need_user,
                    command=step.command,
                )
                events.append(need_user_event)
                self.store.update_job_step(
                    job.id,
                    step_index,
                    status="need_user",
                    last_observation=preflight_need_user,
                    last_error=preflight_need_user,
                )
                self.store.append_session_note(
                    active_session_id,
                    "Step {0} [need_user]: {1}".format(step.title, preflight_need_user),
                    metadata={"step_id": step.id, "status": "need_user", "attempt": 0},
                )
                progress.emit("need_user", preflight_need_user)
                final_status = "need_user"
                need_user_reason = preflight_need_user
                need_user_step_title = step.title
                blocker_info = self._make_blocker_info(step.title, preflight_need_user)
                self.store.update_job(
                    job.id,
                    status=JOB_STATUS_NEED_USER,
                    current_step_index=step_index,
                    need_user_reason=preflight_need_user,
                    metadata=self._with_job_blocker(job.id, blocker_info),
                    next_retry_at=0.0,
                    touch_heartbeat=True,
                )
                break
            step_events, step_final_status, step_attempts, step_retries, step_rethinks, step_need_user_reason = self._run_step_with_autonomy(
                task=job.task,
                step=step,
                job_id=job.id,
                step_index=step_index,
                execute=execute,
                session_id=active_session_id,
                progress=progress,
                summary=plan.summary,
            )
            events.extend(step_events)
            if step_final_status == "need_user":
                final_status = "need_user"
                need_user_reason = step_need_user_reason
                need_user_step_title = step.title
                blocker_info = self.get_blocker_info(self.store.get_job(job.id) or job)
                break
            if step_final_status == "paused":
                final_status = "paused"
                need_user_step_title = step.title
                break
            if step_final_status == "stopped":
                final_status = "stopped"
                need_user_step_title = step.title
                break
            self.store.update_job_step(job.id, step_index, status="done")
            self.store.update_job(
                job.id,
                status=JOB_STATUS_RUNNING,
                current_step_index=step_index + 1,
                metadata=self._clear_job_blocker(job.id),
                next_retry_at=0.0,
                touch_heartbeat=True,
            )
            final_status = "completed"

        upgrades = self.upgrade_manager.learn_from_events(self.store.recent_events(limit=50))
        promoted_memories = 0
        if resolve and final_status == "completed":
            progress.emit("persist", "promoting resolved context")
            notes = self.store.list_session_notes(active_session_id)
            resolution = self.memory_policy.resolve_session(
                notes,
                outcome_summary="Task resolved: {0}".format(plan.summary),
            )
            promoted_memories = self.close_session(
                active_session_id,
                outcome_summary=resolution.outcome_summary,
                facts=resolution.distilled_facts
                + [
                    "Task summary: {0}".format(plan.summary),
                    "Working language: {0}".format(self.config.working_language),
                ],
            )
        if final_status == "completed":
            self.store.update_job(
                job.id,
                status=JOB_STATUS_DONE,
                current_step_index=len(plan.steps),
                need_user_reason="",
                metadata=self._clear_control_and_blocker(job.id),
                next_retry_at=0.0,
                touch_heartbeat=True,
            )
            self._set_job_progress(job.id, "done", "task resolved")
        elif final_status == "paused":
            self.store.update_job(
                job.id,
                status=JOB_STATUS_PAUSED,
                metadata=self._mark_control(job.id, "pause"),
                touch_heartbeat=True,
            )
            self._set_job_progress(job.id, "blocked", "paused at a safe boundary")
        elif final_status == "stopped":
            self.store.update_job(
                job.id,
                status=JOB_STATUS_STOPPED,
                metadata=self._mark_control(job.id, "stop"),
                touch_heartbeat=True,
            )
            self._set_job_progress(job.id, "blocked", "stopped at a safe boundary")
        self._store_compact_summary(
            active_session_id,
            task=job.task,
            plan=plan,
            events=events,
            final_status=final_status,
            need_user_reason=need_user_reason,
            need_user_step_title=need_user_step_title,
        )
        refreshed_job = self.store.get_job(job.id) or job
        return RunReport(
            session_id=active_session_id,
            plan=plan,
            context=context,
            events=events,
            upgrades=upgrades,
            promoted_memories=promoted_memories,
            final_status=final_status,
            need_user_reason=need_user_reason,
            need_user_step_title=need_user_step_title,
            blocker_info=blocker_info,
            attempt_count=refreshed_job.attempt_count,
            retry_count=refreshed_job.retry_count,
            rethink_count=refreshed_job.rethink_count,
        )

    def resume_due_jobs(
        self,
        limit: int = 5,
        execute: bool = False,
        progress_emitter_factory=None,
    ) -> List[tuple[JobRecord, RunReport]]:
        reports: List[tuple[JobRecord, RunReport]] = []
        self.store.recover_stale_jobs(self.config.job_stale_after_sec)
        for job in self.store.list_resumable_jobs(limit=limit):
            progress_emitter = progress_emitter_factory(job) if progress_emitter_factory else None
            report = self.execute_job(
                job.id,
                execute=execute,
                resolve=bool(execute),
                progress_emitter=progress_emitter,
            )
            reports.append((job, report))
        return reports

    def _topic_from_session(self, session_id: str, fallback: str = "") -> str:
        task = self.store.get_session_task(session_id)
        if task:
            return task[:120]
        return fallback[:120] or "session lesson"

    @staticmethod
    def _rate_limit_from_limits(rpm_limit: int, min_interval_sec: float):
        from .provider_routing import RateLimitState

        derived_interval = (60.0 / float(rpm_limit)) if rpm_limit else 0.0
        return RateLimitState(min_interval_sec=max(float(min_interval_sec), derived_interval))

    def pending_upgrades(self) -> List[UpgradeProposal]:
        return self.upgrade_manager.pending()

    def recent_task_events(self, task: str, limit: int = 8) -> List[ExecutionEvent]:
        return self.store.recent_events_for_task(task, limit=limit)

    def _run_step_with_autonomy(
        self,
        task: str,
        step: PlanStep,
        job_id: str,
        step_index: int,
        execute: bool,
        session_id: str,
        progress: ProgressEmitter,
        summary: str,
    ) -> tuple[List[ExecutionEvent], str, int, int, int, str]:
        max_attempts = max(1, int(self.config.autonomous_retry_limit))
        retry_delay_sec = max(0, int(self.config.autonomous_retry_delay_sec))
        events: List[ExecutionEvent] = []
        attempts_used = 0
        retries_used = 0
        rethinks_used = 0
        current_step = step

        for attempt in range(1, max_attempts + 1):
            refreshed_job = self.store.get_job(job_id)
            if refreshed_job:
                control_signal = str(refreshed_job.metadata.get("control_signal", "")).strip().lower()
                if refreshed_job.status == JOB_STATUS_PAUSED or control_signal == "pause":
                    return events, "paused", attempts_used, retries_used, rethinks_used, ""
                if refreshed_job.status == JOB_STATUS_STOPPED or control_signal == "stop":
                    return events, "stopped", attempts_used, retries_used, rethinks_used, ""
            attempts_used += 1
            self.store.update_job(
                job_id,
                status=JOB_STATUS_RUNNING,
                current_step_index=step_index,
                attempt_delta=1,
                touch_heartbeat=True,
            )
            self.store.update_job_step(job_id, step_index, status="running", attempt_count=attempt)
            phase = "terminal" if execute and current_step.command else "planning"
            detail = step.title if attempt == 1 else "{0} (attempt {1}/{2})".format(step.title, attempt, max_attempts)
            progress.emit(phase, detail)
            self._active_interrupt_job_id = job_id
            try:
                observation, status = self._handle_step(task, current_step, execute=execute)
            except ExecutionInterrupted as exc:
                interrupted_status = "paused" if exc.signal == "pause" else "stopped"
                interrupted_note = "step interrupted by {0} request".format(exc.signal)
                interrupted_event = self.store.record_event(
                    task=task,
                    step_id=current_step.id,
                    status=interrupted_status,
                    observation=interrupted_note,
                    command=current_step.command,
                )
                events.append(interrupted_event)
                self.store.append_session_note(
                    session_id,
                    "Step {0} [{1}]: {2}".format(step.title, interrupted_status, interrupted_note),
                    metadata={"step_id": step.id, "status": interrupted_status, "attempt": attempt},
                )
                self.store.update_job_step(
                    job_id,
                    step_index,
                    status=interrupted_status,
                    attempt_count=attempt,
                    last_observation=interrupted_note,
                    last_error="",
                )
                progress.emit("blocked", interrupted_note)
                return events, interrupted_status, attempts_used, retries_used, rethinks_used, ""
            finally:
                self._active_interrupt_job_id = ""
            attempt_observation = observation if attempt == 1 else "attempt {0}/{1}: {2}".format(
                attempt,
                max_attempts,
                observation,
            )
            event = self.store.record_event(
                task=task,
                step_id=current_step.id,
                status=status,
                observation=attempt_observation,
                command=current_step.command,
            )
            events.append(event)
            self.store.append_session_note(
                session_id,
                "Step {0} [{1}]: {2}".format(step.title, status, attempt_observation),
                metadata={"step_id": step.id, "status": status, "attempt": attempt},
            )
            self.store.update_job_step(
                job_id,
                step_index,
                status="done" if status in {"verified", "planned"} else "failed",
                attempt_count=attempt,
                last_observation=attempt_observation,
                last_error=observation if status == "failed" else "",
            )
            progress.emit("verify", "{0}: {1}".format(step.title, status))

            if status in {"verified", "planned"}:
                if status == "verified":
                    self.store.remember_long_term(
                        text="Verified step for task '{0}': {1}".format(summary, step.objective),
                        kind="semantic",
                        metadata={"step_id": current_step.id},
                    )
                return events, status, attempts_used, retries_used, rethinks_used, ""

            need_user_reason = self._detect_need_user_after_failure(task, current_step, observation)
            if need_user_reason:
                blocker_info = self._make_blocker_info(current_step.title, need_user_reason, observation)
                need_user_event = self.store.record_event(
                    task=task,
                    step_id=current_step.id,
                    status="need_user",
                    observation=need_user_reason,
                    command=current_step.command,
                )
                events.append(need_user_event)
                self.store.append_session_note(
                    session_id,
                    "Step {0} [need_user]: {1}".format(step.title, need_user_reason),
                    metadata={"step_id": current_step.id, "status": "need_user", "attempt": attempt},
                )
                self.store.update_job_step(
                    job_id,
                    step_index,
                    status="need_user",
                    attempt_count=attempt,
                    last_observation=need_user_reason,
                    last_error=need_user_reason,
                )
                self.store.update_job(
                    job_id,
                    status=JOB_STATUS_NEED_USER,
                    current_step_index=step_index,
                    need_user_reason=need_user_reason,
                    metadata=self._with_job_blocker(job_id, blocker_info),
                    next_retry_at=0.0,
                    touch_heartbeat=True,
                )
                progress.emit("need_user", need_user_reason)
                return events, "need_user", attempts_used, retries_used, rethinks_used, need_user_reason

            if attempt >= max_attempts:
                need_user_reason = "Step '{0}' still failed after {1} attempts. Last error: {2}".format(
                    step.title,
                    max_attempts,
                    observation,
                )
                blocker_info = self._make_blocker_info(step.title, need_user_reason, observation)
                need_user_event = self.store.record_event(
                    task=task,
                    step_id=current_step.id,
                    status="need_user",
                    observation=need_user_reason,
                    command=current_step.command,
                )
                events.append(need_user_event)
                self.store.append_session_note(
                    session_id,
                    "Step {0} [need_user]: {1}".format(step.title, need_user_reason),
                    metadata={"step_id": current_step.id, "status": "need_user", "attempt": attempt},
                )
                self.store.update_job_step(
                    job_id,
                    step_index,
                    status="need_user",
                    attempt_count=attempt,
                    last_observation=need_user_reason,
                    last_error=observation,
                )
                self.store.update_job(
                    job_id,
                    status=JOB_STATUS_NEED_USER,
                    current_step_index=step_index,
                    need_user_reason=need_user_reason,
                    metadata=self._with_job_blocker(job_id, blocker_info),
                    next_retry_at=0.0,
                    touch_heartbeat=True,
                )
                return events, "need_user", attempts_used, retries_used, rethinks_used, need_user_reason

            rethinks_used += 1
            self.store.update_job(job_id, status=JOB_STATUS_RETHINKING, rethink_delta=1, touch_heartbeat=True)
            current_step, rethink_note = self._rethink_step(
                task=task,
                step=current_step,
                observation=observation,
                attempt=attempt,
                max_attempts=max_attempts,
                session_id=session_id,
            )
            progress.emit("rethink", rethink_note)
            rethink_event = self.store.record_event(
                task=task,
                step_id=current_step.id,
                status="rethinking",
                observation=rethink_note,
                command=current_step.command,
            )
            events.append(rethink_event)
            self.store.append_session_note(
                session_id,
                "Step {0} [rethinking]: {1}".format(step.title, rethink_note),
                metadata={"step_id": current_step.id, "status": "rethinking", "attempt": attempt},
            )
            self.store.update_job_step(
                job_id,
                step_index,
                status="rethinking",
                attempt_count=attempt,
                last_observation=rethink_note,
            )

            retries_used += 1
            retry_note = "Retry scheduled for step '{0}' after attempt {1}/{2}. Waiting {3}s.".format(
                step.title,
                attempt,
                max_attempts,
                retry_delay_sec,
            )
            retry_event = self.store.record_event(
                task=task,
                step_id=current_step.id,
                status="retrying",
                observation=retry_note,
                command=current_step.command,
            )
            events.append(retry_event)
            self.store.append_session_note(
                session_id,
                "Step {0} [retrying]: {1}".format(step.title, retry_note),
                metadata={"step_id": current_step.id, "status": "retrying", "attempt": attempt},
            )
            self.store.update_job_step(
                job_id,
                step_index,
                status="retry_wait",
                attempt_count=attempt,
                last_observation=retry_note,
                last_error=observation,
            )
            self.store.update_job(
                job_id,
                status=JOB_STATUS_RETRY_WAIT,
                current_step_index=step_index,
                retry_delta=1,
                next_retry_at=time.time() + retry_delay_sec,
                touch_heartbeat=True,
            )
            progress.emit("retry", "retrying {0} in {1}s".format(step.title, retry_delay_sec))
            if retry_delay_sec > 0:
                self.sleep_fn(retry_delay_sec)

        return events, "need_user", attempts_used, retries_used, rethinks_used, "Autonomous execution stopped."

    @staticmethod
    def _job_progress_state(job: Optional[JobRecord]) -> dict:
        metadata = dict(job.metadata) if job else {}
        progress = metadata.get("progress")
        if not isinstance(progress, dict):
            return {}
        return {
            "phase": str(progress.get("phase", "")).strip(),
            "detail": str(progress.get("detail", "")).strip(),
            "updated_at": float(progress.get("updated_at", 0.0) or 0.0),
        }

    def _set_job_progress(self, job_id: str, phase: str, detail: str = "") -> None:
        job = self.store.get_job(job_id)
        metadata = dict(job.metadata) if job else {}
        metadata["progress"] = {
            "phase": str(phase).strip(),
            "detail": self._limit_text(detail.strip(), 220) if detail else "",
            "updated_at": time.time(),
        }
        self.store.update_job(job_id, metadata=metadata, touch_heartbeat=True)

    def _with_job_blocker(self, job_id: str, blocker_info: BlockerInfo) -> dict:
        job = self.store.get_job(job_id)
        metadata = dict(job.metadata) if job else {}
        metadata["need_user"] = {
            "category": blocker_info.category,
            "missing": blocker_info.missing,
            "why_needed": blocker_info.why_needed,
            "blocked_step": blocker_info.blocked_step,
            "what_to_send": blocker_info.what_to_send,
            "resume_hint": blocker_info.resume_hint,
            "detail": blocker_info.detail,
        }
        return metadata

    def _clear_job_blocker(self, job_id: str) -> dict:
        job = self.store.get_job(job_id)
        metadata = dict(job.metadata) if job else {}
        metadata.pop("need_user", None)
        return metadata

    def _mark_control(self, job_id: str, signal: str) -> dict:
        job = self.store.get_job(job_id)
        metadata = dict(job.metadata) if job else {}
        metadata["control_signal"] = signal
        metadata["control_updated_at"] = time.time()
        return metadata

    def _clear_control_and_blocker(self, job_id: str) -> dict:
        job = self.store.get_job(job_id)
        metadata = dict(job.metadata) if job else {}
        metadata.pop("need_user", None)
        metadata.pop("control_signal", None)
        return metadata

    def _make_blocker_info(self, step_title: str, reason: str, observation: str = "") -> BlockerInfo:
        lowered = " ".join([reason, observation]).lower()
        if "placeholder" in lowered or "user-specific values" in lowered:
            return BlockerInfo(
                category="missing_values",
                missing="User-specific values or secrets are still placeholders.",
                why_needed="The agent cannot safely continue without real values.",
                blocked_step=step_title,
                what_to_send="Send the real key, id, token, path, or config value that replaces the placeholder.",
                resume_hint="After you send the values, the task can restart from this blocked step.",
                detail=reason,
            )
        if "user-only action" in lowered or self._contains_any(lowered, self.USER_ACTION_ONLY_PATTERNS):
            return BlockerInfo(
                category="user_action",
                missing="A human-only action is required.",
                why_needed="The step needs a login, approval, captcha, QR scan, or similar action the agent cannot perform alone.",
                blocked_step=step_title,
                what_to_send="Complete the action yourself, then reply that it is done or send the resulting code/link/status.",
                resume_hint="After confirmation, the agent can continue from the same step.",
                detail=reason,
            )
        if "missing user-provided data" in lowered or "credentials" in lowered or "api key" in lowered or "token" in lowered:
            return BlockerInfo(
                category="missing_access",
                missing="Access data, credentials, or identifiers are missing.",
                why_needed="The agent needs them to call the provider, service, or account safely.",
                blocked_step=step_title,
                what_to_send="Send the missing key/token/id/credential or tell the agent where it is already stored.",
                resume_hint="Once the access data is available, the task can resume without re-planning the whole flow.",
                detail=reason,
            )
        return BlockerInfo(
            category="retry_exhausted",
            missing="The agent could not finish this step safely after repeated attempts.",
            why_needed="A human decision is needed to choose a new direction or provide extra context.",
            blocked_step=step_title,
            what_to_send="Send the missing detail, preferred direction, or permission to change the approach.",
            resume_hint="After your reply, the retry budget can start again from the blocked step.",
            detail=reason,
        )

    def _rethink_step(
        self,
        task: str,
        step: PlanStep,
        observation: str,
        attempt: int,
        max_attempts: int,
        session_id: str,
    ) -> tuple[PlanStep, str]:
        failure_query = "{0} {1} failure {2}".format(task, step.title, observation)
        memory_hints = self.recall(failure_query, limit=2, session_id=session_id)
        hint_text = " | ".join(memory_hints[:1]) if memory_hints else ""
        lowered = observation.lower()

        if "timeout" in lowered:
            strategy = "last attempt timed out, so the next attempt should narrow scope or use a cheaper check first"
        elif "allowlist" in lowered or "rejected by safety policy" in lowered:
            strategy = "last attempt hit a safety policy, so the next attempt should reconsider the approach before repeating"
        elif "permission" in lowered:
            strategy = "last attempt hit a permission issue, so the next attempt should avoid repeating the same assumption"
        else:
            strategy = "last attempt failed, so the agent should review memory and try a revised approach"

        rethink_note = "Reconsidering step '{0}' after attempt {1}/{2}: {3}".format(
            step.title,
            attempt,
            max_attempts,
            strategy,
        )
        if hint_text:
            rethink_note += ". Memory hint: {0}".format(hint_text[:220])
        return step, rethink_note

    def _detect_need_user_before_step(self, task: str, step: PlanStep) -> str:
        combined = " ".join(part for part in [task, step.title, step.objective, step.command or ""] if part).lower()
        if "<" in combined and ">" in combined:
            return "This step appears to contain placeholder values that must be filled by the user before execution."
        if "your_" in combined or "your-" in combined:
            return "This step appears to require user-specific values or secrets before execution."
        if self._contains_any(combined, self.USER_ACTION_ONLY_PATTERNS):
            return "This task requires a user-only action that the agent cannot complete alone."
        if self._contains_any(combined, self.USER_REQUIRED_TERMS) and self._contains_any(combined, self.USER_REQUIREMENT_CUES):
            return "This task needs user-provided data or access before the agent can continue."
        return ""

    def _detect_need_user_after_failure(self, task: str, step: PlanStep, observation: str) -> str:
        lowered = observation.lower()
        if self._contains_any(lowered, self.RETRYABLE_FAILURE_HINTS):
            return ""
        if self._contains_any(lowered, self.USER_ACTION_ONLY_PATTERNS):
            return "The task is blocked on a user-only action, so the agent is returning immediately for input."
        if self._contains_any(lowered, self.USER_REQUIRED_TERMS) and self._contains_any(lowered, self.USER_REQUIREMENT_CUES):
            return "The task is blocked on missing user-provided data or access, so more retries would be wasteful."
        if any(
            phrase in lowered
            for phrase in (
                "api key is missing",
                "token is missing",
                "missing credentials",
                "credentials required",
                "password required",
                "chat id is required",
                "user action required",
                "interactive login required",
                "please provide",
                "cannot proceed without",
                "нужен ключ",
                "нужен токен",
                "нужен id",
                "нужен пароль",
                "нужны учетные данные",
                "требуется действие пользователя",
            )
        ):
            return "The task is blocked on missing user input, so the agent is returning immediately instead of retrying."
        return ""

    @staticmethod
    def _contains_any(text: str, patterns: tuple[str, ...]) -> bool:
        return any(pattern in text for pattern in patterns)

    def _handle_step(self, task: str, step: PlanStep, execute: bool) -> tuple[str, str]:
        if not execute or not step.command:
            observation = (
                "planned step only; objective='{0}'; verification='{1}'".format(
                    step.objective, step.verification_hint
                )
            )
            return observation, "planned"

        try:
            result = self.executor.run(
                step.command,
                interruption_check=lambda: self._step_interrupt_signal(self._active_interrupt_job_id),
            )
            observation = self.executor.format_observation(result)
            status = "verified" if self.verifier.verify(step, observation) else "failed"
            return observation, status
        except ExecutionInterrupted:
            raise
        except Exception as exc:  # noqa: BLE001
            observation = "execution error: {0}".format(exc)
            return observation, "failed"

    def _step_interrupt_signal(self, job_id: str) -> str:
        if not job_id:
            return ""
        job = self.store.get_job(job_id)
        if not job:
            return ""
        control_signal = str(job.metadata.get("control_signal", "")).strip().lower()
        if control_signal in {"pause", "stop"}:
            return control_signal
        if job.status == JOB_STATUS_PAUSED:
            return "pause"
        if job.status == JOB_STATUS_STOPPED:
            return "stop"
        return ""
