from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ProviderErrorSignal:
    message: str = ""
    status_code: int = 0
    error_code: str = ""
    retry_after_sec: float = 0.0
    provider_name: str = ""
    provider_kind: str = ""
    model_name: str = ""


@dataclass
class ProviderErrorClassification:
    category: str
    confidence: float
    reason: str
    retry_after_sec: float = 0.0
    should_cooldown: bool = False
    should_learn_interval: bool = False


class ProviderErrorClassifier:
    RATE_LIMIT_PATTERNS = (
        "rate limit",
        "too many requests",
        "retry after",
        "requests per minute",
        "request rate",
        "rpm limit",
        "try again in",
    )
    TOKEN_LIMIT_PATTERNS = (
        "tokens per minute",
        "token rate limit",
        "tpm",
        "token quota per minute",
        "too many tokens",
    )
    QUOTA_PATTERNS = (
        "insufficient_quota",
        "quota exceeded",
        "current quota",
        "out of credits",
        "credit balance",
        "billing",
        "payment required",
    )
    AUTH_PATTERNS = (
        "invalid api key",
        "unauthorized",
        "authentication",
        "forbidden",
        "permission denied",
        "access denied",
        "bad api key",
    )
    CONTEXT_PATTERNS = (
        "context length",
        "maximum context length",
        "prompt is too long",
        "too many input tokens",
        "context window",
        "token limit exceeded for input",
    )
    OVERLOAD_PATTERNS = (
        "server overloaded",
        "temporarily unavailable",
        "overloaded",
        "capacity",
        "service unavailable",
        "gateway timeout",
        "bad gateway",
        "try again later",
    )

    def classify(self, signal: ProviderErrorSignal) -> ProviderErrorClassification:
        haystack = " ".join(
            part.strip().lower()
            for part in [signal.message, signal.error_code, signal.provider_name, signal.provider_kind, signal.model_name]
            if part
        )
        status_code = int(signal.status_code or 0)
        retry_after_sec = float(signal.retry_after_sec or 0.0)

        if self._contains_any(haystack, self.QUOTA_PATTERNS) or signal.error_code.lower() in {"insufficient_quota"}:
            return ProviderErrorClassification(
                category="quota_exhausted",
                confidence=0.95,
                reason="message/code indicates quota or billing exhaustion",
                retry_after_sec=retry_after_sec,
            )

        if status_code in {401, 403} or self._contains_any(haystack, self.AUTH_PATTERNS):
            return ProviderErrorClassification(
                category="auth",
                confidence=0.94,
                reason="status/message indicates authentication or permission failure",
                retry_after_sec=retry_after_sec,
            )

        if status_code == 413 or self._contains_any(haystack, self.CONTEXT_PATTERNS):
            return ProviderErrorClassification(
                category="context_limit",
                confidence=0.93,
                reason="message indicates the prompt or context is too large",
                retry_after_sec=retry_after_sec,
            )

        if self._contains_any(haystack, self.TOKEN_LIMIT_PATTERNS):
            return ProviderErrorClassification(
                category="token_limit",
                confidence=0.93,
                reason="message indicates a tokens-per-minute style pacing limit",
                retry_after_sec=retry_after_sec,
                should_cooldown=True,
                should_learn_interval=True,
            )

        if retry_after_sec > 0 or status_code == 429 or self._contains_any(haystack, self.RATE_LIMIT_PATTERNS):
            return ProviderErrorClassification(
                category="rate_limit",
                confidence=0.9 if (status_code == 429 or retry_after_sec > 0) else 0.82,
                reason="status/message indicates request pacing pressure",
                retry_after_sec=retry_after_sec,
                should_cooldown=True,
                should_learn_interval=True,
            )

        if status_code in {502, 503, 504, 529} or self._contains_any(haystack, self.OVERLOAD_PATTERNS):
            return ProviderErrorClassification(
                category="temporary_overload",
                confidence=0.86,
                reason="status/message indicates a temporary provider-side outage or overload",
                retry_after_sec=retry_after_sec,
                should_cooldown=True,
                should_learn_interval=False,
            )

        if retry_after_sec > 0:
            return ProviderErrorClassification(
                category="unknown",
                confidence=0.5,
                reason="retry-after exists but the error class is otherwise unclear",
                retry_after_sec=retry_after_sec,
                should_cooldown=True,
                should_learn_interval=False,
            )

        return ProviderErrorClassification(
            category="unknown",
            confidence=0.35,
            reason="error did not match a known provider policy pattern",
            retry_after_sec=retry_after_sec,
        )

    @staticmethod
    def _contains_any(haystack: str, patterns: tuple[str, ...]) -> bool:
        return any(pattern in haystack for pattern in patterns)
