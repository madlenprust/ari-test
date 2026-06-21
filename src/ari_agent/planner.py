from __future__ import annotations

import re
import uuid
import time
from typing import Callable, Dict, List, Optional, Tuple

from .language import WorkingLanguageProfile
from .llm import LLMProviderError, ProviderLLMClient
from .models import PlanStep, TaskPlan
from .provider_registry import ProviderRegistry
from .provider_routing import ProviderRouter, TaskClassifier


class HeuristicPlanner:
    """Offline planner that keeps prompts small and action granularity high."""

    def create_plan(self, task: str) -> TaskPlan:
        cleaned = " ".join(task.strip().split())
        fragments = self._extract_fragments(cleaned)
        steps: List[PlanStep] = []

        if fragments:
            for fragment in fragments[:5]:
                objective, command = self._split_command(fragment)
                steps.append(
                    PlanStep(
                        id=self._step_id(),
                        title=self._title_for(objective),
                        objective=objective,
                        command=command,
                        verification_hint="Confirm the fragment is materially addressed before moving on.",
                    )
                )
        else:
            steps.extend(
                [
                    PlanStep(
                        id=self._step_id(),
                        title="Inspect state",
                        objective="Inspect the current Linux workspace and constraints relevant to the task.",
                        verification_hint="The agent should know the initial state and blockers.",
                    ),
                    PlanStep(
                        id=self._step_id(),
                        title="Execute smallest change",
                        objective="Perform the smallest useful change that advances the task safely.",
                        verification_hint="Check that the change completed without obvious errors.",
                    ),
                    PlanStep(
                        id=self._step_id(),
                        title="Verify result",
                        objective="Verify the new state with a direct check before continuing.",
                        verification_hint="Prefer a cheap deterministic check over more reasoning.",
                    ),
                ]
            )

        return TaskPlan(task=task, summary=self._summarize(cleaned), steps=steps)

    @staticmethod
    def _extract_fragments(text: str) -> List[str]:
        parts = re.split(r"[.;]\s+|\n+", text)
        return [part.strip() for part in parts if len(part.strip()) > 18]

    @staticmethod
    def _split_command(fragment: str) -> Tuple[str, Optional[str]]:
        if "cmd:" not in fragment.lower():
            return fragment, None
        match = re.search(r"^(.*?)(?:\s+cmd:\s*)(.+)$", fragment, flags=re.IGNORECASE)
        if not match:
            return fragment, None
        objective = match.group(1).strip()
        command = match.group(2).strip()
        return objective or "Execute command", command or None

    @staticmethod
    def _summarize(text: str) -> str:
        if len(text) <= 140:
            return text
        return text[:137] + "..."

    @staticmethod
    def _title_for(fragment: str) -> str:
        words = fragment.split()
        return " ".join(words[:4]).capitalize()

    @staticmethod
    def _step_id() -> str:
        return str(uuid.uuid4())[:8]


class LLMPlanner:
    """Small JSON-only planner with a safe heuristic fallback."""

    MAX_BLOCKING_DELAY_SEC = 5.0

    def __init__(
        self,
        provider_registry: ProviderRegistry,
        provider_router: ProviderRouter,
        task_classifier: TaskClassifier,
        language_profile: WorkingLanguageProfile,
        llm_client: Optional[ProviderLLMClient] = None,
        fallback: Optional[HeuristicPlanner] = None,
        report_request: Optional[Callable[[str, str], None]] = None,
        report_success: Optional[Callable[[str, str], None]] = None,
        report_error: Optional[Callable[[str, str, str, int, str, float], object]] = None,
        sleep_fn: Optional[Callable[[float], None]] = None,
    ) -> None:
        self.provider_registry = provider_registry
        self.provider_router = provider_router
        self.task_classifier = task_classifier
        self.language_profile = language_profile
        self.llm_client = llm_client or ProviderLLMClient()
        self.fallback = fallback or HeuristicPlanner()
        self.report_request = report_request
        self.report_success = report_success
        self.report_error = report_error
        self.sleep_fn = sleep_fn or time.sleep

    def create_plan(self, task: str) -> TaskPlan:
        task_profile = self.task_classifier.classify(task)
        complexity_override = self.provider_registry.get_task_override(task_profile.complexity)
        primary_override = self.provider_registry.get_task_override("primary")
        override = complexity_override or primary_override
        force_preferred = bool(primary_override and not complexity_override)
        override_reason = "primary override" if force_preferred else "simple-task override"
        decision = self.provider_router.choose_with_override(
            self.provider_registry.list_providers(),
            task_profile,
            preferred_provider_model=override,
            force_preferred=force_preferred,
            override_reason=override_reason,
        )
        if not decision:
            return self.fallback.create_plan(task)

        provider = self.provider_registry.get_provider(decision.provider_name)
        if not provider:
            return self.fallback.create_plan(task)

        internal_task = self.language_profile.prepare_internal_task(task)
        if decision.delay_sec > self.MAX_BLOCKING_DELAY_SEC:
            return self.fallback.create_plan(task)
        if decision.delay_sec > 0:
            self.sleep_fn(decision.delay_sec)
        if self.report_request:
            self.report_request(provider.name, decision.model_name)
        try:
            payload = self.llm_client.create_plan_payload(provider, decision.model_name, internal_task)
        except LLMProviderError as exc:
            if self.report_error:
                self.report_error(
                    provider.name,
                    decision.model_name,
                    exc.message,
                    exc.status_code,
                    exc.error_code,
                    exc.retry_after_sec,
                )
            return self.fallback.create_plan(task)
        except Exception as exc:
            if self.report_error:
                self.report_error(provider.name, decision.model_name, str(exc), 0, "", 0.0)
            return self.fallback.create_plan(task)

        if self.report_success:
            self.report_success(provider.name, decision.model_name)
        return self._plan_from_payload(task, payload) or self.fallback.create_plan(task)

    def _plan_from_payload(self, task: str, payload: Dict[str, object]) -> Optional[TaskPlan]:
        raw_steps = payload.get("steps", [])
        if not isinstance(raw_steps, list) or not raw_steps:
            return None

        steps: List[PlanStep] = []
        for item in raw_steps[:5]:
            if not isinstance(item, dict):
                continue
            objective = " ".join(str(item.get("objective", "")).split()).strip()
            title = " ".join(str(item.get("title", "")).split()).strip()
            verification_hint = " ".join(str(item.get("verification_hint", "")).split()).strip()
            command_raw = str(item.get("command", "") or "").strip()
            command = command_raw or None
            if not objective:
                continue
            if not title:
                title = self.fallback._title_for(objective)
            if not verification_hint:
                verification_hint = "Confirm the step outcome before moving on."
            steps.append(
                PlanStep(
                    id=self.fallback._step_id(),
                    title=title[:80],
                    objective=objective[:280],
                    command=command[:240] if command else None,
                    verification_hint=verification_hint[:180],
                )
            )

        if not steps:
            return None

        summary = " ".join(str(payload.get("summary", "")).split()).strip()
        if not summary:
            summary = self.fallback._summarize(task)
        return TaskPlan(task=task, summary=self.fallback._summarize(summary), steps=steps)
