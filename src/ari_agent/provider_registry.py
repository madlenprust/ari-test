from __future__ import annotations

from dataclasses import asdict
from typing import Dict, List, Optional

from .provider_routing import ModelProfile, ProviderProfile, RateLimitState
from .runtime import RuntimeConfigStore


class ProviderRegistry:
    def __init__(self, runtime_store: RuntimeConfigStore) -> None:
        self.runtime_store = runtime_store

    def list_providers(self) -> List[ProviderProfile]:
        payload = self.runtime_store.load()
        providers = payload.get("providers", [])
        return [self._decode_provider(item) for item in providers]

    def save_provider(self, provider: ProviderProfile) -> None:
        payload = self.runtime_store.load()
        providers = [self._decode_provider(item) for item in payload.get("providers", [])]
        filtered = [item for item in providers if item.name != provider.name]
        filtered.append(provider)
        self._save_payload(payload, filtered)

    def get_provider(self, name: str) -> Optional[ProviderProfile]:
        for provider in self.list_providers():
            if provider.name == name:
                return provider
        return None

    def update_model_rate_limit(self, provider_name: str, model_name: str, rate_limit: RateLimitState) -> None:
        providers = self.list_providers()
        for provider in providers:
            if provider.name != provider_name:
                continue
            for model in provider.models:
                if model.name == model_name:
                    model.rate_limit = rate_limit
            self.save_provider(provider)
            return

    def delete_provider(self, provider_name: str) -> bool:
        payload = self.runtime_store.load()
        providers = [self._decode_provider(item) for item in payload.get("providers", [])]
        filtered = [item for item in providers if item.name != provider_name]
        if len(filtered) == len(providers):
            return False
        self._save_payload(payload, filtered)
        return True

    def delete_model(self, provider_name: str, model_name: str) -> bool:
        payload = self.runtime_store.load()
        providers = [self._decode_provider(item) for item in payload.get("providers", [])]
        changed = False
        filtered: List[ProviderProfile] = []
        for provider in providers:
            if provider.name != provider_name:
                filtered.append(provider)
                continue
            remaining_models = [model for model in provider.models if model.name != model_name]
            if len(remaining_models) != len(provider.models):
                changed = True
            if not remaining_models:
                continue
            provider.models = remaining_models
            filtered.append(provider)
        if not changed:
            return False
        self._save_payload(payload, filtered)
        return True

    def set_provider_enabled(self, provider_name: str, enabled: bool) -> bool:
        providers = self.list_providers()
        for provider in providers:
            if provider.name != provider_name:
                continue
            provider.enabled = bool(enabled)
            self.save_provider(provider)
            return True
        return False

    def get_task_override(self, complexity: str) -> Optional[tuple[str, str]]:
        payload = self.runtime_store.load()
        overrides = payload.get("provider_overrides", {}) or {}
        selected = overrides.get(str(complexity).strip().lower(), {})
        if not isinstance(selected, dict):
            return None
        provider_name = str(selected.get("provider_name", "")).strip()
        model_name = str(selected.get("model_name", "")).strip()
        if not provider_name or not model_name:
            return None
        return provider_name, model_name

    def set_task_override(self, complexity: str, provider_name: str, model_name: str) -> None:
        payload = self.runtime_store.load()
        overrides = payload.get("provider_overrides", {}) or {}
        overrides[str(complexity).strip().lower()] = {
            "provider_name": provider_name.strip(),
            "model_name": model_name.strip(),
        }
        payload["provider_overrides"] = overrides
        self.runtime_store.save(payload)

    def clear_task_override(self, complexity: str) -> None:
        payload = self.runtime_store.load()
        overrides = payload.get("provider_overrides", {}) or {}
        normalized = str(complexity).strip().lower()
        if normalized in overrides:
            overrides.pop(normalized, None)
            payload["provider_overrides"] = overrides
            self.runtime_store.save(payload)

    def list_task_overrides(self) -> Dict[str, Dict[str, str]]:
        payload = self.runtime_store.load()
        raw = payload.get("provider_overrides", {}) or {}
        normalized: Dict[str, Dict[str, str]] = {}
        if not isinstance(raw, dict):
            return normalized
        for complexity, selected in raw.items():
            if not isinstance(selected, dict):
                continue
            provider_name = str(selected.get("provider_name", "")).strip()
            model_name = str(selected.get("model_name", "")).strip()
            if not provider_name or not model_name:
                continue
            normalized[str(complexity).strip().lower()] = {
                "provider_name": provider_name,
                "model_name": model_name,
            }
        return normalized

    def _save_payload(self, payload: Dict[str, object], providers: List[ProviderProfile]) -> None:
        payload["providers"] = [self._encode_provider(item) for item in providers]
        payload["provider_overrides"] = self._normalize_overrides(payload.get("provider_overrides", {}), providers)
        self.runtime_store.save(payload)

    @staticmethod
    def _normalize_overrides(raw_overrides: object, providers: List[ProviderProfile]) -> Dict[str, Dict[str, str]]:
        if not isinstance(raw_overrides, dict):
            return {}
        available_pairs = {(provider.name, model.name) for provider in providers for model in provider.models}
        normalized: Dict[str, Dict[str, str]] = {}
        for complexity, selected in raw_overrides.items():
            if not isinstance(selected, dict):
                continue
            provider_name = str(selected.get("provider_name", "")).strip()
            model_name = str(selected.get("model_name", "")).strip()
            if not provider_name or not model_name:
                continue
            if (provider_name, model_name) not in available_pairs:
                continue
            normalized[str(complexity).strip().lower()] = {
                "provider_name": provider_name,
                "model_name": model_name,
            }
        return normalized

    @staticmethod
    def _encode_provider(provider: ProviderProfile) -> Dict[str, object]:
        return {
            "name": provider.name,
            "kind": provider.kind,
            "local": provider.local,
            "paid": provider.paid,
            "enabled": provider.enabled,
            "priority": provider.priority,
            "api_base": provider.api_base,
            "api_key_env": provider.api_key_env,
            "models": [
                {
                    "name": model.name,
                    "reasoning_level": model.reasoning_level,
                    "max_context_tokens": model.max_context_tokens,
                    "local": model.local,
                    "paid": model.paid,
                    "quality": model.quality,
                    "speed": model.speed,
                    "cost_tier": model.cost_tier,
                    "rpm_limit": model.rpm_limit,
                    "tpm_limit": model.tpm_limit,
                    "rate_limit": asdict(model.rate_limit),
                }
                for model in provider.models
            ],
        }

    @staticmethod
    def _decode_provider(payload: Dict[str, object]) -> ProviderProfile:
        models_payload = payload.get("models", [])
        models: List[ModelProfile] = []
        for item in models_payload:
            if not isinstance(item, dict):
                continue
            rate_limit_payload = item.get("rate_limit", {}) or {}
            models.append(
                ModelProfile(
                    name=str(item.get("name", "")),
                    reasoning_level=str(item.get("reasoning_level", "medium")),
                    max_context_tokens=int(item.get("max_context_tokens", 0) or 0),
                    local=bool(item.get("local", False)),
                    paid=bool(item.get("paid", False)),
                    quality=float(item.get("quality", 0.5) or 0.5),
                    speed=float(item.get("speed", 0.5) or 0.5),
                    cost_tier=str(item.get("cost_tier", "cheap")),
                    rpm_limit=int(item.get("rpm_limit", 0) or 0),
                    tpm_limit=int(item.get("tpm_limit", 0) or 0),
                    rate_limit=RateLimitState(
                        min_interval_sec=float(rate_limit_payload.get("min_interval_sec", 0.0) or 0.0),
                        learned_interval_sec=float(rate_limit_payload.get("learned_interval_sec", 0.0) or 0.0),
                        cooldown_until=float(rate_limit_payload.get("cooldown_until", 0.0) or 0.0),
                        last_request_at=float(rate_limit_payload.get("last_request_at", 0.0) or 0.0),
                        last_limit_at=float(
                            rate_limit_payload.get(
                                "last_limit_at",
                                rate_limit_payload.get("last_429_at", 0.0),
                            )
                            or 0.0
                        ),
                        consecutive_limit_hits=int(
                            rate_limit_payload.get(
                                "consecutive_limit_hits",
                                rate_limit_payload.get("consecutive_429", 0),
                            )
                            or 0
                        ),
                        last_error_category=str(rate_limit_payload.get("last_error_category", "")),
                    ),
                )
            )
        return ProviderProfile(
            name=str(payload.get("name", "")),
            kind=str(payload.get("kind", "custom")),
            local=bool(payload.get("local", False)),
            paid=bool(payload.get("paid", False)),
            enabled=bool(payload.get("enabled", True)),
            priority=int(payload.get("priority", 50) or 50),
            api_base=str(payload.get("api_base", "")),
            api_key_env=str(payload.get("api_key_env", "")),
            models=models,
        )
