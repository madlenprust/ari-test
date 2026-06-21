from __future__ import annotations

import os
from typing import Dict, List

from .config import AgentConfig
from .diagnostics import DoctorReport
from .provider_routing import ProviderProfile


def provider_bootstrap_spec(preset: str) -> dict:
    presets = {
        "ollama-local": {
            "name": "ollama",
            "kind": "ollama",
            "model": "gemma3:4b",
            "local": True,
            "paid": False,
            "reasoning": "low",
            "quality": 0.45,
            "speed": 0.85,
            "cost_tier": "cheap",
            "rpm_limit": 30,
            "tpm_limit": 0,
            "min_interval_sec": 0.0,
            "priority": 80,
            "api_base": "http://127.0.0.1:11434",
            "api_key_env": "",
        },
        "openrouter-free": {
            "name": "openrouter",
            "kind": "openrouter",
            "model": "openai/gpt-4o-mini",
            "local": False,
            "paid": False,
            "reasoning": "medium",
            "quality": 0.62,
            "speed": 0.72,
            "cost_tier": "cheap",
            "rpm_limit": 12,
            "tpm_limit": 0,
            "min_interval_sec": 5.0,
            "priority": 70,
            "api_base": "https://openrouter.ai/api/v1",
            "api_key_env": "OPENROUTER_API_KEY",
        },
        "gemini-free": {
            "name": "gemini",
            "kind": "gemini",
            "model": "gemini-3.5-flash",
            "local": False,
            "paid": False,
            "reasoning": "medium",
            "quality": 0.70,
            "speed": 0.82,
            "cost_tier": "cheap",
            "rpm_limit": 10,
            "tpm_limit": 0,
            "min_interval_sec": 6.0,
            "priority": 72,
            "api_base": "https://generativelanguage.googleapis.com/v1beta/openai",
            "api_key_env": "GEMINI_API_KEY",
        },
        "openai-premium": {
            "name": "openai",
            "kind": "openai",
            "model": "gpt-5",
            "local": False,
            "paid": True,
            "reasoning": "high",
            "quality": 0.95,
            "speed": 0.60,
            "cost_tier": "premium",
            "rpm_limit": 0,
            "tpm_limit": 0,
            "min_interval_sec": 0.0,
            "priority": 60,
            "api_base": "https://api.openai.com/v1",
            "api_key_env": "OPENAI_API_KEY",
        },
    }
    return dict(presets[preset])


def format_provider_doctor(
    config: AgentConfig,
    providers: List[ProviderProfile],
    language: str = "en",
    overrides: Dict[str, Dict[str, str]] | None = None,
) -> str:
    is_ru = language == "ru"
    task_overrides = overrides or {}
    lines = [
        "диагностика провайдеров" if is_ru else "provider doctor",
        ("planner backend: {0}" if not is_ru else "backend планировщика: {0}").format(config.planner_backend),
        ("providers total: {0}" if not is_ru else "провайдеров всего: {0}").format(len(providers)),
    ]
    local_count = sum(1 for provider in providers if provider.local or any(model.local for model in provider.models))
    paid_count = sum(1 for provider in providers if provider.paid or any(model.paid for model in provider.models))
    free_count = sum(
        1
        for provider in providers
        if not (provider.local or any(model.local for model in provider.models))
        and not (provider.paid or any(model.paid for model in provider.models))
    )
    lines.append(
        ("coverage: local={0} free={1} paid={2}" if not is_ru else "покрытие: local={0} free={1} paid={2}").format(
            local_count, free_count, paid_count
        )
    )

    if not providers:
        lines.append("статус: провайдеры ещё не зарегистрированы." if is_ru else "status: no providers are registered yet.")
    elif config.planner_backend in {"llm", "auto"}:
        lines.append(
            "статус: LLM-планировщик уже может маршрутизировать через настроенных провайдеров."
            if is_ru
            else "status: LLM planner can route through the configured providers."
        )
    else:
        lines.append(
            (
                "статус: провайдеры зарегистрированы, но backend планировщика сейчас `{0}`."
                if is_ru
                else "status: providers are registered, but planner backend is currently `{0}`."
            ).format(config.planner_backend)
        )

    if providers:
        lines.append("настроенные провайдеры:" if is_ru else "configured providers:")
        for provider in providers[:8]:
            model_parts = []
            for model in provider.models[:4]:
                auth_state = "n/a"
                if provider.api_key_env:
                    auth_state = "env:ok" if os.getenv(provider.api_key_env, "").strip() else "env:missing"
                model_parts.append(
                    "{0}(reasoning={1}, tier={2}, {3})".format(
                        model.name,
                        model.reasoning_level,
                        model.cost_tier,
                        auth_state,
                    )
                )
            lines.append(
                "- {0} [{1}] local={2} paid={3} api_base={4} models={5}".format(
                    provider.name,
                    provider.kind,
                    provider.local,
                    provider.paid,
                    provider.api_base or "-",
                    ", ".join(model_parts) or "-",
                )
            )

    if task_overrides:
        lines.append("override-модели по типу задач:" if is_ru else "task-type model overrides:")
        for complexity, selected in sorted(task_overrides.items()):
            lines.append(
                "- {0}: {1}/{2}".format(
                    complexity,
                    selected.get("provider_name", "-"),
                    selected.get("model_name", "-"),
                )
            )

    recommendations = []
    if local_count == 0:
        recommendations.append(
            "добавь локальный cheap stack: ari provider-bootstrap ollama-local"
            if is_ru
            else "add local cheap stack: ari provider-bootstrap ollama-local"
        )
    if free_count == 0:
        recommendations.append(
            "добавь free/cheap remote stack: ari provider-bootstrap gemini-free"
            if is_ru
            else "add free/cheap remote stack: ari provider-bootstrap gemini-free"
        )
        recommendations.append(
            "альтернатива free remote stack: ari provider-bootstrap openrouter-free"
            if is_ru
            else "alternative free remote stack: ari provider-bootstrap openrouter-free"
        )
    if paid_count == 0:
        recommendations.append(
            "добавь premium fallback: ari provider-bootstrap openai-premium"
            if is_ru
            else "add premium fallback: ari provider-bootstrap openai-premium"
        )
    if "simple" not in task_overrides and providers:
        recommendations.append(
            "назначь дешёвую модель для простых задач: ari provider-simple <provider> <model>"
            if is_ru
            else "set a cheaper model for simple tasks: ari provider-simple <provider> <model>"
        )
    if config.planner_backend not in {"llm", "auto"} and providers:
        recommendations.append(
            "включи routed planning: export ARI_AGENT_PLANNER_BACKEND=llm"
            if is_ru
            else "enable routed planning: export ARI_AGENT_PLANNER_BACKEND=llm"
        )
    missing_envs = []
    for provider in providers:
        if provider.api_key_env and not os.getenv(provider.api_key_env, "").strip():
            missing_envs.append(provider.api_key_env)
    for env_name in sorted(set(missing_envs)):
        recommendations.append(
            ("задай отсутствующий API key env: export {0}=..." if is_ru else "set missing API key env: export {0}=...").format(
                env_name
            )
        )

    if recommendations:
        lines.append("что сделать дальше:" if is_ru else "recommended next steps:")
        for item in recommendations[:6]:
            lines.append("- {0}".format(item))
    else:
        lines.append("что сделать дальше:" if is_ru else "recommended next steps:")
        lines.append(
            "- стек провайдеров выглядит сбалансированным для alpha: local + free + paid уже на месте."
            if is_ru
            else "- provider stack looks balanced for alpha: local + free + paid are all present."
        )
    lines.append(
        "минимально рекомендуемый alpha-стек: 1 local + 1 free + 1 paid fallback."
        if is_ru
        else "minimum recommended alpha stack: 1 local + 1 free + 1 paid fallback."
    )
    lines.append("полосы выполнения:" if is_ru else "execution lanes:")
    lines.append(
        "- direct: часть частых команд и коротких запросов обрабатывается без LLM вообще."
        if is_ru
        else "- direct: some frequent commands and short requests are handled without using an LLM at all."
    )
    lines.append("логика уровней мышления:" if is_ru else "reasoning policy:")
    lines.append(
        "- low: короткие операторские задачи вроде status, trace, remember, run a known command."
        if is_ru
        else "- low: short operator tasks such as status, trace, remember, or run a known command."
    )
    lines.append(
        "- medium: обычная рабочая реализация, правки кода, добавление провайдера, обновление тестов."
        if is_ru
        else "- medium: normal implementation work such as code edits, adding a provider, or updating tests."
    )
    lines.append(
        "- high: архитектура, сравнение вариантов, root cause, research, risky production decisions."
        if is_ru
        else "- high: architecture, tradeoff comparison, root cause, research, or risky production decisions."
    )
    return "\n".join(lines)


def format_first_run(report: DoctorReport, language: str = "en") -> str:
    is_ru = language == "ru"
    checks = list(getattr(report, "checks", []) or [])
    checks_by_label = {item.label: item for item in checks}
    telegram_ready = checks_by_label.get("telegram_token", None)
    telegram_is_configured = bool(telegram_ready and telegram_ready.level != "warn")
    lines = [
        ("Итог первого запуска Ari: {0}" if is_ru else "Ari first-run summary: {0}").format(report.summary),
        ("задачи: active={0} queued={1} blocked={2} paused={3} done={4}" if is_ru else "jobs: active={0} queued={1} blocked={2} paused={3} done={4}").format(
            report.active_jobs,
            report.queued_jobs,
            report.blocked_jobs,
            report.paused_jobs,
            report.done_jobs,
        ),
        ("провайдеры: {0}" if is_ru else "providers: {0}").format(report.provider_count),
    ]
    if report.actions:
        lines.append("сначала исправь это:" if is_ru else "fix these first:")
        for action in report.actions[:4]:
            lines.append("- {0}".format(action.detail))
            if action.command:
                lines.append("  cmd: {0}".format(action.command))
    else:
        lines.append("рантайм выглядит готовым к живому alpha-прогону." if is_ru else "runtime looks ready for a live alpha pass.")
    if telegram_is_configured:
        lines.extend(
            [
                "",
                "telegram alpha checklist:" if not is_ru else "telegram alpha-чеклист:",
                "1. run `./deploy/ubuntu/smoke-test.sh`" if not is_ru else "1. запусти `./deploy/ubuntu/smoke-test.sh`",
                "2. send `привет` and confirm Ari replies without heavy progress UI"
                if not is_ru
                else "2. отправь `привет` и проверь, что Ari отвечает без тяжёлого progress UI",
                "3. send `исследуй проект и найди где находится entrypoint CLI` and confirm one status message plus a final answer"
                if not is_ru
                else "3. отправь `исследуй проект и найди где находится entrypoint CLI` и проверь, что есть одно status-сообщение и финальный ответ",
                "4. send a task with a missing secret, then check `/status` and `/why`"
                if not is_ru
                else "4. отправь задачу с отсутствующим секретом и затем проверь `/status` и `/why`",
                "5. during a longer task, test `/pause`, `/resume`, and `/stop`"
                if not is_ru
                else "5. на длинной задаче проверь `/pause`, `/resume` и `/stop`",
            ]
        )
    else:
        lines.extend(
            [
                "",
                "local alpha checklist before Telegram:" if not is_ru else "локальный alpha-чеклист до Telegram:",
                "1. run `./deploy/ubuntu/smoke-test.sh`" if not is_ru else "1. запусти `./deploy/ubuntu/smoke-test.sh`",
                "2. run `ari doctor` and confirm the env/data/systemd checks make sense"
                if not is_ru
                else "2. запусти `ari doctor` и проверь, что env/data/systemd проверки выглядят разумно",
                "3. add at least one provider later through `ari setup` or `ari provider-bootstrap ...`"
                if not is_ru
                else "3. позже добавь хотя бы одного провайдера через `ari setup` или `ari provider-bootstrap ...`",
                "4. connect Telegram later with `ari setup` or `ari telegram-connect ...` when you want the chat interface"
                if not is_ru
                else "4. позже подключи Telegram через `ari setup` или `ari telegram-connect ...`, когда понадобится чатовый интерфейс",
                "5. after Telegram is connected, rerun `ari first-run` and complete the Telegram checks"
                if not is_ru
                else "5. после подключения Telegram снова запусти `ari first-run` и уже пройди Telegram-проверки",
            ]
        )
    if report.actions:
        lines.append(
            "цель: сначала закрой пункты выше, и только потом доверяй рантайму как always-on."
            if is_ru
            else "goal: clear the actions above before trusting the runtime as always-on."
        )
    else:
        lines.append(
            "цель: если все пять проверок проходят, Ubuntu alpha runtime готов к реальным задачам."
            if is_ru
            else "goal: if all five checks pass, the Ubuntu alpha runtime is ready for real tasks."
        )
    return "\n".join(lines)
