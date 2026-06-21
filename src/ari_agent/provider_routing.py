from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class RateLimitState:
    min_interval_sec: float = 0.0
    learned_interval_sec: float = 0.0
    cooldown_until: float = 0.0
    last_request_at: float = 0.0
    last_limit_at: float = 0.0
    consecutive_limit_hits: int = 0
    last_error_category: str = ""


@dataclass
class ModelProfile:
    name: str
    reasoning_level: str = "medium"
    max_context_tokens: int = 0
    local: bool = False
    paid: bool = False
    quality: float = 0.5
    speed: float = 0.5
    cost_tier: str = "cheap"
    rpm_limit: int = 0
    tpm_limit: int = 0
    rate_limit: RateLimitState = field(default_factory=RateLimitState)


@dataclass
class ProviderProfile:
    name: str
    kind: str
    local: bool = False
    paid: bool = False
    enabled: bool = True
    priority: int = 50
    api_base: str = ""
    api_key_env: str = ""
    models: List[ModelProfile] = field(default_factory=list)


@dataclass
class TaskProfile:
    task: str
    complexity: str = "medium"
    importance: str = "normal"
    reasoning_effort: str = "medium"
    requires_deep_reasoning: bool = False
    prefer_local: bool = True
    tolerate_delay: bool = True
    operator_like: bool = False


@dataclass
class RoutingDecision:
    provider_name: str
    model_name: str
    score: float
    reason: str
    delay_sec: float = 0.0


class TaskClassifier:
    SIMPLE_MARKERS = (
        "list",
        "show",
        "find",
        "read",
        "open",
        "hello",
        "ping",
        "check",
        "status",
        "trace",
        "queue",
        "jobs",
        "remember",
        "save",
        "run",
        "execute",
        "print",
        "статус",
        "покажи",
        "прочитай",
        "открой",
        "запомни",
        "сохрани",
        "запусти",
        "выполни",
        "проверь",
    )
    DEEP_MARKERS = (
        "design",
        "architecture",
        "analyze",
        "debug",
        "root cause",
        "deep",
        "complex",
        "research",
        "migrate",
        "compare",
        "choose",
        "tradeoff",
        "strategy",
        "architect",
        "проанализ",
        "исслед",
        "архитект",
        "сравни",
        "выбери",
        "стратег",
        "почему",
    )
    IMPORTANT_MARKERS = ("production", "critical", "important", "security", "billing", "payment")
    LOW_RISK_COMMAND_MARKERS = (
        "pwd",
        "ls",
        "cat",
        "status",
        "trace",
        "jobs",
        "doctor",
        "памят",
        "очеред",
    )

    def classify(self, task: str) -> TaskProfile:
        lowered = " ".join(task.lower().split())
        token_count = len([token for token in lowered.split(" ") if token])
        operator_like = self._is_operator_like(lowered, token_count)
        deep_like = self._is_deep_like(lowered, token_count)

        complexity = "medium"
        reasoning_effort = "medium"
        if operator_like:
            complexity = "simple"
            reasoning_effort = "low"
        if deep_like:
            complexity = "deep"
            reasoning_effort = "high"

        importance = "high" if any(marker in lowered for marker in self.IMPORTANT_MARKERS) else "normal"
        if importance == "high" and reasoning_effort != "high":
            reasoning_effort = "medium"
        requires_deep_reasoning = reasoning_effort == "high"
        prefer_local = reasoning_effort == "low"
        tolerate_delay = reasoning_effort != "low"
        return TaskProfile(
            task=task,
            complexity=complexity,
            importance=importance,
            reasoning_effort=reasoning_effort,
            requires_deep_reasoning=requires_deep_reasoning,
            prefer_local=prefer_local,
            tolerate_delay=tolerate_delay,
            operator_like=operator_like,
        )

    def _is_operator_like(self, lowered: str, token_count: int) -> bool:
        if any(marker in lowered for marker in self.DEEP_MARKERS):
            return False
        if token_count > 22 or len(lowered) > 140:
            return False
        if lowered.startswith("/"):
            return True
        if any(marker in lowered for marker in self.SIMPLE_MARKERS):
            return True
        if any(marker in lowered for marker in self.LOW_RISK_COMMAND_MARKERS) and token_count <= 16:
            return True
        return False

    def _is_deep_like(self, lowered: str, token_count: int) -> bool:
        if any(marker in lowered for marker in self.DEEP_MARKERS):
            return True
        if len(lowered) > 180 or token_count > 28:
            return True
        return False


class ProviderRouter:
    def __init__(self, now_fn=None) -> None:
        self.now_fn = now_fn or time.time

    def choose(self, providers: List[ProviderProfile], task_profile: TaskProfile) -> Optional[RoutingDecision]:
        return self.choose_with_override(providers, task_profile, preferred_provider_model=None)

    def choose_with_override(
        self,
        providers: List[ProviderProfile],
        task_profile: TaskProfile,
        preferred_provider_model: Optional[tuple[str, str]] = None,
        *,
        force_preferred: bool = False,
        override_reason: str = "simple-task override",
    ) -> Optional[RoutingDecision]:
        if preferred_provider_model and (force_preferred or task_profile.reasoning_effort == "low"):
            preferred = self._choose_preferred(providers, task_profile, preferred_provider_model)
            if preferred:
                preferred.reason = "{0}, {1}".format(override_reason, preferred.reason)
                return preferred

        candidates: List[RoutingDecision] = []
        now = float(self.now_fn())
        for provider in providers:
            if not provider.enabled:
                continue
            for model in provider.models:
                score, delay_sec, reason = self._score(provider, model, task_profile, now)
                candidates.append(
                    RoutingDecision(
                        provider_name=provider.name,
                        model_name=model.name,
                        score=score,
                        reason=reason,
                        delay_sec=delay_sec,
                    )
                )
        if not candidates:
            return None
        candidates.sort(key=lambda item: item.score, reverse=True)
        return candidates[0]

    def _choose_preferred(
        self,
        providers: List[ProviderProfile],
        task_profile: TaskProfile,
        preferred_provider_model: tuple[str, str],
    ) -> Optional[RoutingDecision]:
        provider_name, model_name = preferred_provider_model
        now = float(self.now_fn())
        for provider in providers:
            if not provider.enabled or provider.name != provider_name:
                continue
            for model in provider.models:
                if model.name != model_name:
                    continue
                score, delay_sec, reason = self._score(provider, model, task_profile, now)
                return RoutingDecision(
                    provider_name=provider.name,
                    model_name=model.name,
                    score=score + 0.50,
                    reason=reason,
                    delay_sec=delay_sec,
                )
        return None

    def _score(
        self,
        provider: ProviderProfile,
        model: ModelProfile,
        task_profile: TaskProfile,
        now: float,
    ) -> tuple[float, float, str]:
        delay_sec = self._required_delay(model.rate_limit, now)
        score = 0.0
        reasons: List[str] = []

        if task_profile.reasoning_effort == "low":
            score += 0.40 if (provider.local or model.local) else 0.0
            score += 0.25 if not (provider.paid or model.paid) else -0.05
            score += 0.10 if model.cost_tier == "cheap" else 0.0
            score += 0.08 if model.reasoning_level in {"low", "medium"} else -0.04
            reasons.append("low-reasoning bias")
        elif task_profile.reasoning_effort == "medium":
            score += 0.20 if model.reasoning_level in {"medium", "high"} else -0.03
            score += 0.10 if not (provider.paid or model.paid) else 0.0
            reasons.append("medium-reasoning bias")
        else:
            score += 0.34 if model.reasoning_level == "high" else -0.10
            score += 0.20 if (provider.paid or model.paid) else -0.05
            score += 0.16 * model.quality
            reasons.append("high-reasoning bias")

        if task_profile.importance == "high":
            score += 0.14 * model.quality
            if provider.paid or model.paid:
                score += 0.12
            reasons.append("high-importance bias")

        if task_profile.operator_like and (provider.local or model.local):
            score += 0.10
            reasons.append("operator-like")

        if task_profile.prefer_local and (provider.local or model.local):
            score += 0.18
            reasons.append("prefer-local")

        score += (provider.priority / 100.0) * 0.10
        score += model.speed * 0.06

        if delay_sec > 0:
            penalty = min(0.35, delay_sec / 120.0)
            score -= penalty
            reasons.append("throttled {0:.1f}s".format(delay_sec))

        if model.rate_limit.consecutive_limit_hits >= 2:
            score -= 0.18
            reasons.append("recent-limit-hits")

        return score, delay_sec, ", ".join(reasons)

    @staticmethod
    def _required_delay(rate_limit: RateLimitState, now: float) -> float:
        required_interval = max(rate_limit.min_interval_sec, rate_limit.learned_interval_sec)
        interval_wait = max(0.0, required_interval - max(0.0, now - rate_limit.last_request_at))
        cooldown_wait = max(0.0, rate_limit.cooldown_until - now)
        return max(interval_wait, cooldown_wait)


class AdaptiveThrottle:
    def on_request(self, model: ModelProfile, now: Optional[float] = None) -> None:
        current = float(now or time.time())
        model.rate_limit.last_request_at = current

    def on_success(self, model: ModelProfile, now: Optional[float] = None) -> None:
        current = float(now or time.time())
        rate_limit = model.rate_limit
        rate_limit.consecutive_limit_hits = 0
        rate_limit.last_error_category = ""
        if rate_limit.last_request_at:
            observed_gap = max(0.0, current - rate_limit.last_request_at)
            if observed_gap > 0:
                learned = rate_limit.learned_interval_sec
                rate_limit.learned_interval_sec = observed_gap if learned == 0 else ((learned * 0.7) + (observed_gap * 0.3))
        rate_limit.cooldown_until = 0.0

    def on_limit_hit(
        self,
        model: ModelProfile,
        retry_after_sec: float = 0.0,
        now: Optional[float] = None,
        *,
        learn_interval: bool = True,
        error_category: str = "rate_limit",
        minimum_pause_sec: float = 5.0,
    ) -> None:
        current = float(now or time.time())
        rate_limit = model.rate_limit
        rate_limit.last_limit_at = current
        rate_limit.consecutive_limit_hits += 1
        rate_limit.last_error_category = error_category
        fallback_pause = max(rate_limit.min_interval_sec, rate_limit.learned_interval_sec, minimum_pause_sec)
        exponential = fallback_pause * max(1.0, min(8.0, float(2 ** max(0, rate_limit.consecutive_limit_hits - 1))))
        pause = max(float(retry_after_sec or 0.0), exponential)
        rate_limit.cooldown_until = current + pause
        if learn_interval:
            rate_limit.learned_interval_sec = max(rate_limit.learned_interval_sec, min(pause, 90.0))
