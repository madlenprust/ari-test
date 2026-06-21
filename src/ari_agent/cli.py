from __future__ import annotations

import argparse
import getpass
import os
from pathlib import Path
import sys
import time
from typing import Callable

from .agent import AriAgent
from .bootstrap import format_first_run, format_provider_doctor, provider_bootstrap_spec
from .config import AgentConfig
from .diagnostics import RuntimeDoctor
from .runtime import RuntimeConfigStore
from .support import build_support_bundle
from .telegram import TelegramAgentService, TelegramBotClient, TelegramBotSettings
from .watchdog import JobWatchdog
from .worker import JobWorkerService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Ari Linux-first autonomous agent")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("init", help="Initialize the local agent store")

    session_open = subparsers.add_parser("session-open", help="Open a short-term session")
    session_open.add_argument("task", help="Task description")

    session_note = subparsers.add_parser("session-note", help="Append to short-term memory")
    session_note.add_argument("session_id", help="Session identifier")
    session_note.add_argument("text", help="Short-term note")

    session_close = subparsers.add_parser("session-close", help="Promote a resolved session into long-term memory")
    session_close.add_argument("session_id", help="Session identifier")
    session_close.add_argument("summary", help="Resolution summary")
    session_close.add_argument("--fact", action="append", default=[], help="Curated fact to promote")

    session_flush = subparsers.add_parser("session-flush", help="Flush short-term notes into long-term memory")
    session_flush.add_argument("session_id", help="Session identifier")
    session_flush.add_argument("--summary", default="", help="Optional outcome summary for the flush")

    remember = subparsers.add_parser("remember", help="Store a memory")
    remember.add_argument("text", help="Text to store")
    remember.add_argument("--kind", default="episodic", help="Memory kind")

    remember_fact = subparsers.add_parser("remember-fact", help="Store a current fact in fact memory")
    remember_fact.add_argument("key", help="Fact key")
    remember_fact.add_argument("value", help="Fact value")
    remember_fact.add_argument("--source", default="manual", help="Source label")

    remember_this = subparsers.add_parser("remember-this", help="Store a note directly in large knowledge memory")
    remember_this.add_argument("text", help="Text to index")
    remember_this.add_argument("--title", default="Manual memory", help="Knowledge title")
    remember_this.add_argument("--source", default="manual", help="Source label")

    remember_lesson = subparsers.add_parser("remember-lesson", help="Store a paired do/avoid lesson")
    remember_lesson.add_argument("topic", help="Lesson topic")
    remember_lesson.add_argument("--do", action="append", default=[], help="Confirmed step that worked")
    remember_lesson.add_argument("--avoid", action="append", default=[], help="Step or pattern to avoid")
    remember_lesson.add_argument("--summary", default="", help="Short lesson summary")

    recall = subparsers.add_parser("recall", help="Search memory")
    recall.add_argument("query", help="Query text")
    recall.add_argument("--limit", type=int, default=5, help="Maximum memories")
    recall.add_argument("--session-id", help="Active short-term session")

    memory_review = subparsers.add_parser("memory-review", help="Review suggested memory movements")
    memory_review.add_argument("--session-id", help="Inspect a short-term session")

    memory_apply = subparsers.add_parser("memory-apply", help="Apply safe automatic memory movements")
    memory_apply.add_argument("--session-id", help="Optional session to flush first")
    memory_apply.add_argument("--archive-limit", type=int, default=3, help="Maximum long-term archives to apply")

    archive_memory = subparsers.add_parser("archive-memory", help="Archive a long-term memory into knowledge memory")
    archive_memory.add_argument("memory_id", help="Long-term memory id")
    archive_memory.add_argument("--title", default="", help="Optional archive title")

    ingest = subparsers.add_parser("ingest", help="Ingest a document into large knowledge memory")
    ingest.add_argument("title", help="Document title")
    ingest.add_argument("path", help="Path to a text or markdown file")
    ingest.add_argument("--source", default="", help="Document source label")

    telegram_connect = subparsers.add_parser("telegram-connect", help="Save Telegram bot settings")
    telegram_connect.add_argument("token", help="Telegram bot token")
    telegram_connect.add_argument("--admin-chat-id", default="", help="Optional single allowed chat id")
    telegram_connect.add_argument("--auto-execute", action="store_true", help="Allow autonomous command execution")
    telegram_connect.add_argument(
        "--background-worker",
        action="store_true",
        help="Store queue-only Telegram settings for worker mode: inline execution off, Telegram resume off",
    )
    telegram_connect.add_argument(
        "--skip-verify",
        action="store_true",
        help="Save Telegram settings without calling getMe immediately",
    )

    subparsers.add_parser("telegram-poll", help="Run the Telegram bot with long polling")

    telegram_note = subparsers.add_parser("telegram-note", help="Send one important summary note to the Telegram admin chat")
    telegram_note.add_argument("text", help="Important note text")
    telegram_note.add_argument("--title", default="", help="Optional short title")
    telegram_note.add_argument("--chat-id", default="", help="Override chat id instead of using the configured admin chat")

    telegram_send_file = subparsers.add_parser("telegram-send-file", help="Send a documentation or report file to the Telegram admin chat")
    telegram_send_file.add_argument("path", help="Path to file")
    telegram_send_file.add_argument("--caption", default="", help="Optional file caption")
    telegram_send_file.add_argument("--chat-id", default="", help="Override chat id instead of using the configured admin chat")

    provider_add = subparsers.add_parser("provider-add", help="Register a model provider and routing profile")
    provider_add.add_argument("name", help="Provider name")
    provider_add.add_argument("model", help="Model name")
    provider_add.add_argument("--kind", default="custom", help="Provider kind, for example ollama or openai")
    provider_add.add_argument("--local", action="store_true", help="Mark provider/model as local-first")
    provider_add.add_argument("--paid", action="store_true", help="Mark provider/model as paid")
    provider_add.add_argument("--reasoning", default="medium", help="Reasoning level: low, medium, high")
    provider_add.add_argument("--quality", type=float, default=0.5, help="Relative quality score 0..1")
    provider_add.add_argument("--speed", type=float, default=0.5, help="Relative speed score 0..1")
    provider_add.add_argument("--cost-tier", default="cheap", help="cheap, balanced, or premium")
    provider_add.add_argument("--rpm-limit", type=int, default=0, help="Requests per minute limit")
    provider_add.add_argument("--tpm-limit", type=int, default=0, help="Tokens per minute limit")
    provider_add.add_argument("--min-interval-sec", type=float, default=0.0, help="Forced pause between requests")
    provider_add.add_argument("--priority", type=int, default=50, help="Provider priority 0..100")
    provider_add.add_argument("--api-base", default="", help="Provider API base URL")
    provider_add.add_argument("--api-key-env", default="", help="Environment variable that stores the API key")

    provider_bootstrap = subparsers.add_parser("provider-bootstrap", help="Add a provider from a sensible preset")
    provider_bootstrap.add_argument(
        "preset",
        choices=["ollama-local", "gemini-free", "openrouter-free", "openai-premium"],
        help="Provider preset to add",
    )
    provider_bootstrap.add_argument("--name", default="", help="Override provider name")
    provider_bootstrap.add_argument("--model", default="", help="Override model name")
    provider_bootstrap.add_argument("--api-base", default="", help="Override provider API base URL")
    provider_bootstrap.add_argument("--api-key-env", default="", help="Override API key environment variable")
    provider_bootstrap.add_argument("--priority", type=int, default=-1, help="Override provider priority")

    subparsers.add_parser("provider-list", help="List registered providers")
    subparsers.add_parser("provider-doctor", help="Inspect provider coverage and show bootstrap commands")
    provider_remove = subparsers.add_parser("provider-remove", help="Remove a provider and all its models")
    provider_remove.add_argument("provider", help="Provider name")
    provider_model_remove = subparsers.add_parser("provider-model-remove", help="Remove one model from a provider")
    provider_model_remove.add_argument("provider", help="Provider name")
    provider_model_remove.add_argument("model", help="Model name")
    provider_enable = subparsers.add_parser("provider-enable", help="Enable a provider for routing")
    provider_enable.add_argument("provider", help="Provider name")
    provider_disable = subparsers.add_parser("provider-disable", help="Disable a provider for routing")
    provider_disable.add_argument("provider", help="Provider name")
    provider_primary = subparsers.add_parser("provider-primary", help="Assign a provider/model override for the primary brain")
    provider_primary.add_argument("provider", help="Provider name")
    provider_primary.add_argument("model", help="Model name")
    subparsers.add_parser("provider-primary-clear", help="Clear the primary provider/model override")
    provider_simple = subparsers.add_parser("provider-simple", help="Assign a provider/model override for simple tasks")
    provider_simple.add_argument("provider", help="Provider name")
    provider_simple.add_argument("model", help="Model name")
    subparsers.add_parser("provider-simple-clear", help="Clear the simple-task provider/model override")

    provider_pick = subparsers.add_parser("provider-pick", help="Choose the best provider for a task")
    provider_pick.add_argument("task", help="Task text used for routing")

    provider_error = subparsers.add_parser("provider-error", help="Record a provider error and classify its meaning")
    provider_error.add_argument("provider", help="Provider name")
    provider_error.add_argument("model", help="Model name")
    provider_error.add_argument("--message", default="", help="Provider error message")
    provider_error.add_argument("--status-code", type=int, default=0, help="Optional HTTP status code")
    provider_error.add_argument("--error-code", default="", help="Optional provider error code")
    provider_error.add_argument("--retry-after-sec", type=float, default=0.0, help="Retry-After delay if known")

    provider_429 = subparsers.add_parser("provider-429", help="Backward-compatible alias for a rate-limit error")
    provider_429.add_argument("provider", help="Provider name")
    provider_429.add_argument("model", help="Model name")
    provider_429.add_argument("--retry-after-sec", type=float, default=0.0, help="Retry-After delay if known")

    provider_request = subparsers.add_parser("provider-request", help="Record that a provider request has started")
    provider_request.add_argument("provider", help="Provider name")
    provider_request.add_argument("model", help="Model name")

    provider_success = subparsers.add_parser("provider-success", help="Record a successful provider request")
    provider_success.add_argument("provider", help="Provider name")
    provider_success.add_argument("model", help="Model name")

    run = subparsers.add_parser("run", help="Create a plan and optionally execute commands")
    run.add_argument("task", help="Task description")
    run.add_argument("--execute", action="store_true", help="Run commands attached to steps")
    run.add_argument("--session-id", help="Reuse an active short-term session")
    run.add_argument("--resolve", action="store_true", help="Promote outcome to long-term memory and clear short-term notes")

    jobs = subparsers.add_parser("jobs", help="List recent jobs")
    jobs.add_argument("--limit", type=int, default=10, help="Maximum jobs to show")

    status = subparsers.add_parser("status", help="Show the latest job state or a specific job")
    status.add_argument("job", nargs="?", help="Optional job id or short prefix")

    why = subparsers.add_parser("why", help="Explain why a job is blocked")
    why.add_argument("job", nargs="?", help="Optional job id or short prefix")

    trace = subparsers.add_parser("trace", help="Show recent execution events for a job")
    trace.add_argument("job", nargs="?", help="Optional job id or short prefix")
    trace.add_argument("--limit", type=int, default=8, help="Maximum events to show")

    watchdog = subparsers.add_parser("watchdog", help="Run or inspect the lightweight job supervisor")
    watchdog.add_argument("--once", action="store_true", help="Inspect jobs once and exit")
    watchdog.add_argument("--interval-sec", type=float, default=10.0, help="Loop interval for watchdog mode")
    watchdog.add_argument("--limit", type=int, default=10, help="Maximum due jobs to inspect or resume")
    watchdog.add_argument("--execute-due", action="store_true", help="Resume due jobs after inspection")

    worker = subparsers.add_parser("worker", help="Run the background job worker")
    worker.add_argument("--once", action="store_true", help="Process due jobs once and exit")
    worker.add_argument("--interval-sec", type=float, default=10.0, help="Worker polling interval")
    worker.add_argument("--limit", type=int, default=3, help="Maximum due jobs to process in one loop")

    subparsers.add_parser("doctor", help="Inspect alpha runtime readiness and show setup gaps")
    subparsers.add_parser("first-run", help="Show the practical Ubuntu alpha first-run checklist")
    setup = subparsers.add_parser("setup", help="Open the interactive post-install setup wizard")
    setup.add_argument("--skip-verify", action="store_true", help="Do not verify Telegram bot settings during setup")
    support_bundle = subparsers.add_parser("support-bundle", help="Create a redacted support bundle for debugging")
    support_bundle.add_argument("--output-dir", default="", help="Optional output directory for the zip bundle")
    support_bundle.add_argument("--journal-lines", type=int, default=120, help="How many recent service log lines to collect")
    support_bundle.add_argument("--send-telegram", action="store_true", help="Send the generated bundle to the configured Telegram admin chat")
    support_bundle.add_argument("--chat-id", default="", help="Override Telegram chat id when using --send-telegram")

    subparsers.add_parser("upgrades", help="List pending self-upgrade proposals")
    return parser


def _cli_language() -> str:
    lang = str(os.getenv("LANG", "") or "").strip().lower()
    return "ru" if lang.startswith("ru") else "en"


def _pick_job(agent: AriAgent, job_ref: str = ""):
    reference = str(job_ref or "").strip()
    if reference:
        return agent.find_job(reference)
    return agent.latest_job()


def _load_env_file(path: Path) -> dict[str, str]:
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


def _prime_env_from_linux_env_file(home_dir: Path | None = None) -> None:
    base_home = (home_dir or Path.home()).expanduser()
    env_path = base_home / ".config" / "ari-agent" / "ari.env"
    values = _load_env_file(env_path)
    for key, value in values.items():
        if key in os.environ:
            continue
        stripped = str(value or "").strip()
        if not stripped:
            continue
        if stripped.startswith("REPLACE_WITH_") or stripped.startswith("__ARI_"):
            continue
        os.environ[key] = stripped


def _write_env_file(path: Path, updates: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = _load_env_file(path)
    existing.update({key: str(value) for key, value in updates.items()})
    lines = ["{0}={1}".format(key, value) for key, value in sorted(existing.items())]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _store_telegram_settings(
    runtime_store: RuntimeConfigStore,
    config: AgentConfig,
    token: str,
    admin_chat_id: str,
    *,
    auto_execute: bool = True,
) -> None:
    payload = runtime_store.load()
    payload["telegram"] = {
        "bot_token": token,
        "admin_chat_id": admin_chat_id,
        "auto_execute": bool(auto_execute),
        "inline_execution": False,
        "resume_jobs": False,
        "status_message": True,
        "poll_timeout_sec": config.telegram_poll_timeout_sec,
    }
    runtime_store.save(payload)
    _write_env_file(
        config.linux_env_path,
        {
            "ARI_AGENT_DATA_DIR": str(config.data_dir),
            "ARI_TELEGRAM_BOT_TOKEN": token,
            "ARI_TELEGRAM_ADMIN_CHAT_ID": admin_chat_id,
            "ARI_TELEGRAM_AUTO_EXECUTE": "true" if auto_execute else "false",
            "ARI_TELEGRAM_INLINE_EXECUTION": "false",
            "ARI_TELEGRAM_RESUME_JOBS": "false",
            "ARI_TELEGRAM_STATUS_MESSAGE": "true",
        },
    )


def _clear_telegram_settings(runtime_store: RuntimeConfigStore, config: AgentConfig) -> None:
    payload = runtime_store.load()
    payload.pop("telegram", None)
    runtime_store.save(payload)
    _write_env_file(
        config.linux_env_path,
        {
            "ARI_AGENT_DATA_DIR": str(config.data_dir),
            "ARI_TELEGRAM_BOT_TOKEN": "",
            "ARI_TELEGRAM_ADMIN_CHAT_ID": "",
        },
    )


def _prompt_menu(
    title: str,
    options: list[tuple[str, str]],
    *,
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[[str], None] = print,
    default: str = "",
) -> str:
    print_fn(title)
    for index, (_value, label) in enumerate(options, start=1):
        print_fn("  {0}. {1}".format(index, label))
    raw = input_fn("Choose: ").strip()
    if not raw and default:
        return default
    if raw.isdigit():
        selected = int(raw)
        if 1 <= selected <= len(options):
            return options[selected - 1][0]
    normalized = raw.lower()
    for value, _label in options:
        if normalized == value.lower():
            return value
    return default or options[0][0]


def _prompt_text(
    label: str,
    *,
    default: str = "",
    input_fn: Callable[[str], str] = input,
) -> str:
    prompt = "{0} [{1}]: ".format(label, default) if default else "{0}: ".format(label)
    value = input_fn(prompt).strip()
    if not value:
        return default
    return value


def _pick_provider_model(
    agent: AriAgent,
    *,
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[[str], None] = print,
) -> tuple[str, str] | tuple[None, None]:
    providers = agent.list_providers()
    if not providers:
        print_fn("No providers are configured yet.")
        return None, None
    print_fn("Available providers:")
    for provider in providers:
        print_fn("- {0}: {1}".format(provider.name, ", ".join(model.name for model in provider.models) or "-"))
    provider_name = input_fn("Provider name (or `clear`): ").strip()
    if not provider_name:
        return None, None
    if provider_name.lower() == "clear":
        return "clear", ""
    provider = next((item for item in providers if item.name == provider_name), None)
    if not provider:
        print_fn("Unknown provider: {0}".format(provider_name))
        return None, None
    model_name = input_fn("Model name (or `clear`): ").strip()
    if not model_name:
        return None, None
    if model_name.lower() == "clear":
        return "clear", ""
    if not any(model.name == model_name for model in provider.models):
        print_fn("Unknown model for provider {0}: {1}".format(provider_name, model_name))
        return None, None
    return provider_name, model_name


def _run_setup_wizard(
    config: AgentConfig,
    agent: AriAgent,
    runtime_store: RuntimeConfigStore,
    *,
    input_fn: Callable[[str], str] = input,
    secret_input_fn: Callable[[str], str] = getpass.getpass,
    print_fn: Callable[[str], None] = print,
    verify_telegram: bool = True,
    client_factory=TelegramBotClient,
) -> list[str]:
    summary: list[str] = []
    current_token = str(config.telegram_bot_token or "").strip()
    current_chat_id = str(config.telegram_admin_chat_id or "").strip()

    if current_token:
        telegram_action = _prompt_menu(
            "Telegram is already configured.",
            [
                ("leave", "Leave Telegram unchanged"),
                ("reconfigure", "Reconnect or change Telegram settings"),
                ("disable", "Disconnect Telegram for now"),
            ],
            input_fn=input_fn,
            print_fn=print_fn,
            default="leave",
        )
    else:
        telegram_action = _prompt_menu(
            "Telegram is not configured yet.",
            [
                ("configure", "Connect Telegram now"),
                ("skip", "Leave Telegram for later"),
            ],
            input_fn=input_fn,
            print_fn=print_fn,
            default="skip",
        )

    if telegram_action in {"configure", "reconfigure"}:
        token_prompt = "Telegram bot token"
        if current_token:
            token_prompt += " (leave blank to keep current)"
        token_value = secret_input_fn("{0}: ".format(token_prompt)).strip() or current_token
        admin_chat_id = _prompt_text(
            "Telegram admin chat id",
            default=current_chat_id,
            input_fn=input_fn,
        )
        _store_telegram_settings(runtime_store, config, token_value, admin_chat_id, auto_execute=True)
        if verify_telegram:
            client = client_factory(
                TelegramBotSettings(
                    bot_token=token_value,
                    admin_chat_id=admin_chat_id,
                    auto_execute=True,
                    inline_execution=False,
                    resume_jobs=False,
                    status_message=True,
                    poll_timeout_sec=config.telegram_poll_timeout_sec,
                )
            )
            bot_info = client.get_me()
            summary.append("telegram=@{0}".format(bot_info.get("username", "bot")))
        else:
            summary.append("telegram=configured")
    elif telegram_action == "disable":
        _clear_telegram_settings(runtime_store, config)
        summary.append("telegram=disabled")
    else:
        summary.append("telegram=unchanged" if current_token else "telegram=not-configured")

    while True:
        provider_action = _prompt_menu(
            "Provider setup:",
            [
                ("done", "Leave provider settings as they are and continue"),
                ("add_preset", "Add a provider preset"),
                ("remove", "Remove a provider"),
                ("primary", "Set or clear the primary model"),
                ("simple", "Set or clear the simple-task model"),
            ],
            input_fn=input_fn,
            print_fn=print_fn,
            default="done",
        )
        if provider_action == "done":
            break
        if provider_action == "add_preset":
            preset = _prompt_menu(
                "Choose a provider preset:",
                [
                    ("ollama-local", "Ollama local"),
                    ("gemini-free", "Gemini free"),
                    ("openrouter-free", "OpenRouter free"),
                    ("openai-premium", "OpenAI premium"),
                ],
                input_fn=input_fn,
                print_fn=print_fn,
                default="ollama-local",
            )
            spec = provider_bootstrap_spec(preset)
            agent.add_provider(
                name=str(spec["name"]),
                kind=str(spec["kind"]),
                model_name=str(spec["model"]),
                local=bool(spec["local"]),
                paid=bool(spec["paid"]),
                reasoning_level=str(spec["reasoning"]),
                quality=float(spec["quality"]),
                speed=float(spec["speed"]),
                cost_tier=str(spec["cost_tier"]),
                rpm_limit=int(spec["rpm_limit"]),
                tpm_limit=int(spec["tpm_limit"]),
                min_interval_sec=float(spec["min_interval_sec"]),
                priority=int(spec["priority"]),
                api_base=str(spec["api_base"]),
                api_key_env=str(spec["api_key_env"]),
            )
            api_key_env = str(spec.get("api_key_env", "") or "").strip()
            if api_key_env:
                api_key_value = secret_input_fn("{0} (optional, leave blank to skip): ".format(api_key_env)).strip()
                if api_key_value:
                    _write_env_file(config.linux_env_path, {api_key_env: api_key_value})
            summary.append("provider+={0}/{1}".format(spec["name"], spec["model"]))
            continue
        if provider_action == "remove":
            provider_name = input_fn("Provider to remove: ").strip()
            if provider_name and agent.remove_provider(provider_name):
                summary.append("provider-={0}".format(provider_name))
            else:
                print_fn("Provider not found.")
            continue
        if provider_action in {"primary", "simple"}:
            provider_name, model_name = _pick_provider_model(agent, input_fn=input_fn, print_fn=print_fn)
            if provider_name is None:
                continue
            if provider_name == "clear":
                if provider_action == "primary":
                    agent.clear_primary_model()
                    summary.append("primary=cleared")
                else:
                    agent.clear_simple_task_model()
                    summary.append("simple=cleared")
                continue
            if provider_action == "primary":
                agent.set_primary_model(provider_name, model_name)
                summary.append("primary={0}/{1}".format(provider_name, model_name))
            else:
                agent.set_simple_task_model(provider_name, model_name)
                summary.append("simple={0}/{1}".format(provider_name, model_name))

    providers = agent.list_providers()
    overrides = agent.list_task_model_overrides()
    print_fn("")
    print_fn("Setup summary:")
    print_fn("- Telegram: {0}".format("configured" if runtime_store.load().get("telegram") else "not configured"))
    print_fn("- Providers: {0}".format(len(providers)))
    print_fn("- Overrides: {0}".format(", ".join(sorted(overrides.keys())) or "none"))
    print_fn("- Next check: ari doctor")
    return summary


def main() -> None:
    _prime_env_from_linux_env_file()
    parser = build_parser()
    args = parser.parse_args()

    config = AgentConfig.from_env(Path.cwd())
    agent = AriAgent(config)
    agent.initialize()
    runtime_store = RuntimeConfigStore(config.runtime_config_path)

    if args.command == "init":
        print("initialized {0}".format(config.db_path))
        return

    if args.command == "session-open":
        session_id = agent.start_session(args.task)
        print("session {0}".format(session_id))
        return

    if args.command == "session-note":
        agent.remember_session(args.session_id, args.text)
        print("short-term note stored for {0}".format(args.session_id))
        return

    if args.command == "session-close":
        promoted = agent.close_session(args.session_id, args.summary, facts=args.fact)
        print("promoted {0} long-term memories".format(promoted))
        return

    if args.command == "session-flush":
        promoted, summary, flushed = agent.flush_session(args.session_id, outcome_summary=args.summary)
        if flushed:
            print("flushed session into long-term memory: {0} record(s)".format(promoted))
            print("summary: {0}".format(summary))
        else:
            print("session short-term memory is already empty")
            print("summary: {0}".format(summary))
        return

    if args.command == "remember":
        agent.remember(args.text, kind=args.kind)
        print("stored [{0}] {1}".format(args.kind, args.text))
        return

    if args.command == "remember-fact":
        agent.remember_fact(args.key, args.value, source=args.source)
        print("stored fact {0} -> {1}".format(args.key, args.value))
        return

    if args.command == "remember-this":
        chunk_count = agent.remember_this(args.text, title=args.title, source=args.source)
        print("stored in knowledge memory as {0} chunk(s)".format(chunk_count))
        return

    if args.command == "remember-lesson":
        chunk_count = agent.remember_lesson(
            topic=args.topic,
            do_steps=args.do,
            avoid_steps=args.avoid,
            summary=args.summary,
        )
        print("stored paired lesson as {0} chunk(s)".format(chunk_count))
        return

    if args.command == "recall":
        matches = agent.recall(args.query, limit=args.limit, session_id=args.session_id)
        for match in matches:
            print(match)
        return

    if args.command == "memory-review":
        suggestions = agent.review_memory_policy(session_id=args.session_id)
        if not suggestions:
            print("no memory moves suggested")
            return
        for suggestion in suggestions:
            print(
                "- {0} -> {1} [{2}] {3}".format(
                    suggestion.source_layer,
                    suggestion.target_layer,
                    suggestion.action,
                    suggestion.reason,
                )
            )
        return

    if args.command == "memory-apply":
        applied = agent.apply_memory_policy(
            session_id=args.session_id,
            archive_limit=args.archive_limit,
        )
        if not applied:
            print("no safe automatic memory moves applied")
            return
        for item in applied:
            print("- {0}".format(item))
        return

    if args.command == "archive-memory":
        chunk_count = agent.archive_long_term_memory(args.memory_id, title=args.title)
        print("archived to knowledge memory as {0} chunk(s)".format(chunk_count))
        return

    if args.command == "ingest":
        path = Path(args.path)
        content = path.read_text(encoding="utf-8")
        chunk_count = agent.ingest_document(args.title, content, source=args.source or str(path))
        print("ingested {0} chunks".format(chunk_count))
        return

    if args.command == "telegram-connect":
        inline_execution = not bool(args.background_worker)
        resume_jobs = not bool(args.background_worker)
        payload = runtime_store.load()
        payload["telegram"] = {
            "bot_token": args.token,
            "admin_chat_id": args.admin_chat_id,
            "auto_execute": bool(args.auto_execute),
            "inline_execution": inline_execution,
            "resume_jobs": resume_jobs,
            "status_message": True,
            "poll_timeout_sec": config.telegram_poll_timeout_sec,
        }
        runtime_store.save(payload)
        client = TelegramBotClient(
            TelegramBotSettings(
                bot_token=args.token,
                admin_chat_id=args.admin_chat_id,
                auto_execute=bool(args.auto_execute),
                inline_execution=inline_execution,
                resume_jobs=resume_jobs,
                status_message=True,
                poll_timeout_sec=config.telegram_poll_timeout_sec,
            )
        )
        mode = "background-worker" if args.background_worker else "inline"
        if args.skip_verify:
            print("telegram settings saved mode={0}".format(mode))
            return
        bot_info = client.get_me()
        print("connected @{0} mode={1}".format(bot_info.get("username", "bot"), mode))
        return

    if args.command == "setup":
        if not sys.stdin.isatty():
            parser.error("`ari setup` is interactive. Run it from a real terminal.")
        _run_setup_wizard(
            config,
            agent,
            runtime_store,
            verify_telegram=not bool(args.skip_verify),
        )
        return

    if args.command == "telegram-poll":
        if not config.telegram_bot_token:
            parser.error("Telegram bot token is missing. Use telegram-connect or ARI_TELEGRAM_BOT_TOKEN.")
        client = TelegramBotClient(
            TelegramBotSettings(
                bot_token=config.telegram_bot_token,
                poll_timeout_sec=config.telegram_poll_timeout_sec,
                status_message=config.telegram_status_message,
                auto_execute=config.telegram_auto_execute,
                inline_execution=config.telegram_inline_execution,
                resume_jobs=config.telegram_resume_jobs,
                admin_chat_id=config.telegram_admin_chat_id,
            )
        )
        service = TelegramAgentService(agent, client)
        print("polling started")
        service.run_forever()
        return

    if args.command == "telegram-note":
        if not config.telegram_bot_token:
            parser.error("Telegram bot token is missing. Use telegram-connect or ARI_TELEGRAM_BOT_TOKEN.")
        chat_id = args.chat_id or config.telegram_admin_chat_id
        if not chat_id:
            parser.error("Telegram admin chat id is missing. Configure it with telegram-connect or --chat-id.")
        client = TelegramBotClient(
            TelegramBotSettings(
                bot_token=config.telegram_bot_token,
                poll_timeout_sec=config.telegram_poll_timeout_sec,
                status_message=config.telegram_status_message,
                auto_execute=config.telegram_auto_execute,
                inline_execution=config.telegram_inline_execution,
                resume_jobs=config.telegram_resume_jobs,
                admin_chat_id=config.telegram_admin_chat_id,
            )
        )
        service = TelegramAgentService(agent, client)
        service.send_digest(int(chat_id), args.text, title=args.title)
        print("telegram note sent")
        return

    if args.command == "telegram-send-file":
        if not config.telegram_bot_token:
            parser.error("Telegram bot token is missing. Use telegram-connect or ARI_TELEGRAM_BOT_TOKEN.")
        chat_id = args.chat_id or config.telegram_admin_chat_id
        if not chat_id:
            parser.error("Telegram admin chat id is missing. Configure it with telegram-connect or --chat-id.")
        path = Path(args.path)
        if not path.exists() or not path.is_file():
            parser.error("File does not exist: {0}".format(path))
        client = TelegramBotClient(
            TelegramBotSettings(
                bot_token=config.telegram_bot_token,
                poll_timeout_sec=config.telegram_poll_timeout_sec,
                status_message=config.telegram_status_message,
                auto_execute=config.telegram_auto_execute,
                inline_execution=config.telegram_inline_execution,
                resume_jobs=config.telegram_resume_jobs,
                admin_chat_id=config.telegram_admin_chat_id,
            )
        )
        service = TelegramAgentService(agent, client)
        service.send_file(int(chat_id), path.resolve(), caption=args.caption)
        print("telegram file sent")
        return

    if args.command == "provider-add":
        agent.add_provider(
            name=args.name,
            kind=args.kind,
            model_name=args.model,
            local=args.local,
            paid=args.paid,
            reasoning_level=args.reasoning,
            quality=args.quality,
            speed=args.speed,
            cost_tier=args.cost_tier,
            rpm_limit=args.rpm_limit,
            tpm_limit=args.tpm_limit,
            min_interval_sec=args.min_interval_sec,
            priority=args.priority,
            api_base=args.api_base,
            api_key_env=args.api_key_env,
        )
        print("provider saved: {0}/{1}".format(args.name, args.model))
        return

    if args.command == "provider-bootstrap":
        preset = provider_bootstrap_spec(args.preset)
        name = args.name or str(preset["name"])
        model = args.model or str(preset["model"])
        api_base = args.api_base or str(preset["api_base"])
        api_key_env = args.api_key_env or str(preset["api_key_env"])
        priority = args.priority if args.priority >= 0 else int(preset["priority"])
        agent.add_provider(
            name=name,
            kind=str(preset["kind"]),
            model_name=model,
            local=bool(preset["local"]),
            paid=bool(preset["paid"]),
            reasoning_level=str(preset["reasoning"]),
            quality=float(preset["quality"]),
            speed=float(preset["speed"]),
            cost_tier=str(preset["cost_tier"]),
            rpm_limit=int(preset["rpm_limit"]),
            tpm_limit=int(preset["tpm_limit"]),
            min_interval_sec=float(preset["min_interval_sec"]),
            priority=priority,
            api_base=api_base,
            api_key_env=api_key_env,
        )
        print("provider bootstrap saved: {0}/{1} preset={2}".format(name, model, args.preset))
        if api_key_env:
            if os.getenv(api_key_env, "").strip():
                print("api key env present: {0}".format(api_key_env))
            else:
                print("api key env missing: {0}".format(api_key_env))
        return

    if args.command == "provider-list":
        providers = agent.list_providers()
        if not providers:
            print("no providers registered")
            return
        for provider in providers:
            model_names = ", ".join(
                "{0}(min={1:.1f}s, learned={2:.1f}s, hits={3}, last={4})".format(
                    model.name,
                    model.rate_limit.min_interval_sec,
                    model.rate_limit.learned_interval_sec,
                    model.rate_limit.consecutive_limit_hits,
                    model.rate_limit.last_error_category or "-",
                )
                for model in provider.models
            ) or "-"
            print(
                "- {0} [{1}] local={2} paid={3} api_base={4} api_key_env={5} models={6}".format(
                    provider.name,
                    provider.kind,
                    provider.local,
                    provider.paid,
                    provider.api_base or "-",
                    provider.api_key_env or "-",
                    model_names,
                )
            )
        overrides = agent.list_task_model_overrides()
        if overrides:
            print("overrides:")
            for complexity in sorted(overrides):
                selected = overrides[complexity]
                print(
                    "- {0}: {1}/{2}".format(
                        complexity,
                        selected.get("provider_name", "-"),
                        selected.get("model_name", "-"),
                    )
                )
        return

    if args.command == "provider-doctor":
        print(format_provider_doctor(config, agent.list_providers(), overrides=agent.list_task_model_overrides()))
        return

    if args.command == "provider-remove":
        removed = agent.remove_provider(args.provider)
        if not removed:
            parser.error("Provider not found. Check `ari provider-list` first.")
        print("provider removed: {0}".format(args.provider))
        return

    if args.command == "provider-model-remove":
        removed = agent.remove_provider_model(args.provider, args.model)
        if not removed:
            parser.error("Provider/model pair not found. Check `ari provider-list` first.")
        print("provider model removed: {0}/{1}".format(args.provider, args.model))
        return

    if args.command == "provider-enable":
        changed = agent.set_provider_enabled(args.provider, True)
        if not changed:
            parser.error("Provider not found. Check `ari provider-list` first.")
        print("provider enabled: {0}".format(args.provider))
        return

    if args.command == "provider-disable":
        changed = agent.set_provider_enabled(args.provider, False)
        if not changed:
            parser.error("Provider not found. Check `ari provider-list` first.")
        print("provider disabled: {0}".format(args.provider))
        return

    if args.command == "provider-primary":
        provider = next((item for item in agent.list_providers() if item.name == args.provider), None)
        if not provider or not any(model.name == args.model for model in provider.models):
            parser.error("Provider/model pair not found. Check `ari provider-list` first.")
        agent.set_primary_model(args.provider, args.model)
        print("primary model override saved: {0}/{1}".format(args.provider, args.model))
        return

    if args.command == "provider-primary-clear":
        agent.clear_primary_model()
        print("primary model override cleared")
        return

    if args.command == "provider-simple":
        provider = next((item for item in agent.list_providers() if item.name == args.provider), None)
        if not provider or not any(model.name == args.model for model in provider.models):
            parser.error("Provider/model pair not found. Check `ari provider-list` first.")
        agent.set_simple_task_model(args.provider, args.model)
        print("simple-task model override saved: {0}/{1}".format(args.provider, args.model))
        return

    if args.command == "provider-simple-clear":
        agent.clear_simple_task_model()
        print("simple-task model override cleared")
        return

    if args.command == "provider-pick":
        decision = agent.choose_provider_for_task(args.task)
        if not decision:
            print("no provider available")
            return
        print(
            "selected {0}/{1} delay={2:.1f}s reason={3}".format(
                decision.provider_name,
                decision.model_name,
                decision.delay_sec,
                decision.reason,
            )
        )
        return

    if args.command == "provider-error":
        category = agent.report_provider_error(
            args.provider,
            args.model,
            message=args.message,
            status_code=args.status_code,
            error_code=args.error_code,
            retry_after_sec=args.retry_after_sec,
        )
        if not category:
            print("provider or model not found")
            return
        print("provider error recorded for {0}/{1} as {2}".format(args.provider, args.model, category))
        return

    if args.command == "provider-429":
        category = agent.report_provider_error(
            args.provider,
            args.model,
            message="rate limit",
            status_code=429,
            retry_after_sec=args.retry_after_sec,
        )
        if not category:
            print("provider or model not found")
            return
        print("provider error recorded for {0}/{1} as {2}".format(args.provider, args.model, category))
        return

    if args.command == "provider-request":
        agent.report_provider_request(args.provider, args.model)
        print("request recorded for {0}/{1}".format(args.provider, args.model))
        return

    if args.command == "provider-success":
        agent.report_provider_success(args.provider, args.model)
        print("success recorded for {0}/{1}".format(args.provider, args.model))
        return

    if args.command == "run":
        report = agent.run(
            args.task,
            execute=args.execute,
            session_id=args.session_id,
            resolve=args.resolve,
        )
        print("session: {0}".format(report.session_id))
        print("summary: {0}".format(report.plan.summary))
        print("context chars: {0}".format(len(report.context.prompt)))
        if report.context.retrieval_path:
            print("retrieval path: {0}".format(" -> ".join(report.context.retrieval_path)))
        print("steps:")
        for step in report.plan.steps:
            line = "- {0}: {1}".format(step.title, step.objective)
            if step.command:
                line += " [cmd: {0}]".format(step.command)
            print(line)
        print("events:")
        for event in report.events:
            print("- [{0}] {1}".format(event.status, event.observation))
        print("final status: {0}".format(report.final_status))
        if report.retry_count:
            print("retries: {0}".format(report.retry_count))
        if report.rethink_count:
            print("rethinks: {0}".format(report.rethink_count))
        if report.need_user_reason:
            print("need user reason: {0}".format(report.need_user_reason))
        if report.promoted_memories:
            print("promoted memories: {0}".format(report.promoted_memories))
        if report.upgrades:
            print("upgrades:")
            for proposal in report.upgrades:
                print("- {0}: {1}".format(proposal.signature, proposal.reason))
        return

    if args.command == "jobs":
        language = _cli_language()
        jobs = agent.list_jobs(limit=max(1, int(args.limit)))
        if not jobs:
            print("Задач пока нет." if language == "ru" else "No jobs are tracked yet.")
            return
        for index, job in enumerate(jobs):
            if index:
                print("")
            snapshot = agent.job_status_snapshot(job)
            print(TelegramAgentService._format_status(snapshot, language))
        return

    if args.command == "status":
        language = _cli_language()
        job = _pick_job(agent, getattr(args, "job", ""))
        if not job:
            print("Не вижу подходящую задачу." if language == "ru" else "I cannot find a matching job.")
            return
        print(TelegramAgentService._format_status(agent.job_status_snapshot(job), language))
        return

    if args.command == "why":
        language = _cli_language()
        job = _pick_job(agent, getattr(args, "job", ""))
        if not job:
            print("Не вижу подходящую задачу." if language == "ru" else "I cannot find a matching job.")
            return
        print(TelegramAgentService._format_why(agent.job_status_snapshot(job), language))
        return

    if args.command == "trace":
        language = _cli_language()
        job = _pick_job(agent, getattr(args, "job", ""))
        if not job:
            print("Не вижу подходящую задачу." if language == "ru" else "I cannot find a matching job.")
            return
        events = agent.recent_task_events(job.task, limit=max(1, int(args.limit)))
        print(TelegramAgentService._format_trace(job, events, language))
        return

    if args.command == "watchdog":
        watchdog = JobWatchdog(agent.store, stale_after_sec=config.job_stale_after_sec)

        def emit_report(report) -> None:
            print(
                "watchdog active={0} queued={1} retry_wait={2} recovered={3} due={4}".format(
                    report.active_job_count,
                    report.queued_job_count,
                    report.retry_wait_job_count,
                    len(report.recovered_jobs),
                    len(report.due_jobs),
                )
            )
            if report.recovered_jobs:
                print("recovered job ids: {0}".format(", ".join(job.id for job in report.recovered_jobs)))
            if report.due_jobs:
                print("due job ids: {0}".format(", ".join(job.id for job in report.due_jobs)))

        if args.once:
            report = watchdog.inspect(due_limit=args.limit)
            emit_report(report)
            if args.execute_due and report.due_jobs:
                resumed = agent.resume_due_jobs(limit=args.limit, execute=True)
                print("resumed jobs: {0}".format(len(resumed)))
            return

        while True:
            report = watchdog.inspect(due_limit=args.limit)
            emit_report(report)
            if args.execute_due and report.due_jobs:
                resumed = agent.resume_due_jobs(limit=args.limit, execute=True)
                if resumed:
                    print("resumed jobs: {0}".format(len(resumed)))
            time.sleep(max(1.0, float(args.interval_sec)))

    if args.command == "worker":
        worker = JobWorkerService(agent)
        notifier = None
        progress_reporters = {}
        progress_factory = None
        if config.telegram_bot_token:
            client = TelegramBotClient(
                TelegramBotSettings(
                    bot_token=config.telegram_bot_token,
                    poll_timeout_sec=config.telegram_poll_timeout_sec,
                    status_message=config.telegram_status_message,
                    auto_execute=config.telegram_auto_execute,
                    inline_execution=config.telegram_inline_execution,
                    resume_jobs=config.telegram_resume_jobs,
                    admin_chat_id=config.telegram_admin_chat_id,
                )
            )
            service = TelegramAgentService(agent, client)

            def progress_factory(job):
                if str(job.metadata.get("source", "")) != "telegram":
                    return None
                reporter = service.progress_reporter_for_job(job)
                if not reporter:
                    return None
                reporter.begin()
                progress_reporters[job.id] = reporter
                return ProgressEmitter(reporter.update)

            def notifier(job, report) -> None:
                if str(job.metadata.get("source", "")) == "telegram":
                    reporter = progress_reporters.pop(job.id, None)
                    service.notify_job_report(job, report, resumed=False, reporter=reporter)

        if args.once:
            reports = worker.run_once(
                limit=args.limit,
                execute=True,
                on_report=notifier,
                progress_emitter_factory=progress_factory,
            )
            print("processed jobs: {0}".format(len(reports)))
            return
        print("worker started")
        worker.run_forever(
            interval_sec=args.interval_sec or config.worker_poll_interval_sec,
            limit=args.limit,
            execute=True,
            on_report=notifier,
            progress_emitter_factory=progress_factory,
        )
        return

    if args.command == "doctor":
        doctor = RuntimeDoctor(config, agent.store, agent.provider_registry)
        report = doctor.inspect()
        print("doctor: {0}".format(report.summary))
        print(
            "jobs active={0} queued={1} blocked={2} paused={3} done={4}".format(
                report.active_jobs,
                report.queued_jobs,
                report.blocked_jobs,
                report.paused_jobs,
                report.done_jobs,
            )
        )
        print("providers: {0}".format(report.provider_count))
        for check in report.checks:
            print("[{0}] {1}: {2}".format(check.level, check.label, check.detail))
        if report.actions:
            print("next steps:")
            for action in report.actions:
                print("- {0}".format(action.detail))
                if action.command:
                    print("  cmd: {0}".format(action.command))
        return

    if args.command == "first-run":
        doctor = RuntimeDoctor(config, agent.store, agent.provider_registry)
        report = doctor.inspect()
        print(format_first_run(report))
        return

    if args.command == "support-bundle":
        output_dir = Path(args.output_dir).expanduser().resolve() if args.output_dir else None
        bundle_path = build_support_bundle(
            agent,
            output_dir=output_dir,
            journal_lines=max(20, int(args.journal_lines)),
        )
        print("support bundle: {0}".format(bundle_path))
        if args.send_telegram:
            if not config.telegram_bot_token:
                parser.error("Telegram bot token is missing. Use telegram-connect or ARI_TELEGRAM_BOT_TOKEN.")
            chat_id = args.chat_id or config.telegram_admin_chat_id
            if not chat_id:
                parser.error("Telegram admin chat id is missing. Configure it with telegram-connect or --chat-id.")
            client = TelegramBotClient(
                TelegramBotSettings(
                    bot_token=config.telegram_bot_token,
                    poll_timeout_sec=config.telegram_poll_timeout_sec,
                    status_message=config.telegram_status_message,
                    auto_execute=config.telegram_auto_execute,
                    inline_execution=config.telegram_inline_execution,
                    resume_jobs=config.telegram_resume_jobs,
                    admin_chat_id=config.telegram_admin_chat_id,
                )
            )
            service = TelegramAgentService(agent, client)
            service.send_file(int(chat_id), bundle_path, caption="Ari support bundle")
            print("support bundle sent to telegram")
        return

    if args.command == "upgrades":
        proposals = agent.pending_upgrades()
        if not proposals:
            print("no pending upgrade proposals")
            return
        for proposal in proposals:
            print("- {0}: {1}".format(proposal.signature, proposal.suggested_change))
        return

    parser.error("Unknown command")


if __name__ == "__main__":
    main()
