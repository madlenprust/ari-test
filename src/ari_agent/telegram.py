from __future__ import annotations

import json
import mimetypes
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional
from urllib import error, request
import uuid

from .attachments import AttachmentExtractor
from .agent import AriAgent, RunReport
from .bootstrap import format_first_run, format_provider_doctor, provider_bootstrap_spec
from .diagnostics import RuntimeDoctor
from .progress import PHASE_STYLES, ProgressEmitter, ProgressEvent, ProgressState


BOT_API_BASE = "https://api.telegram.org"


@dataclass
class TelegramBotSettings:
    bot_token: str
    poll_timeout_sec: int = 25
    status_message: bool = True
    auto_execute: bool = False
    inline_execution: bool = True
    resume_jobs: bool = True
    admin_chat_id: str = ""


class TelegramBotClient:
    def __init__(self, settings: TelegramBotSettings) -> None:
        self.settings = settings
        self.base_url = "{0}/bot{1}".format(BOT_API_BASE, settings.bot_token)

    def get_me(self) -> Dict[str, object]:
        return self._call("getMe")

    def get_updates(self, offset: Optional[int] = None) -> List[Dict[str, object]]:
        payload: Dict[str, object] = {"timeout": self.settings.poll_timeout_sec, "allowed_updates": ["message", "callback_query"]}
        if offset is not None:
            payload["offset"] = offset
        response = self._call("getUpdates", payload)
        return list(response)

    def send_message(
        self,
        chat_id: int,
        text: str,
        reply_to_message_id: Optional[int] = None,
        disable_notification: bool = True,
        reply_markup: Optional[Dict[str, object]] = None,
    ) -> Dict[str, object]:
        payload: Dict[str, object] = {
            "chat_id": chat_id,
            "text": text,
            "disable_notification": disable_notification,
        }
        if reply_to_message_id:
            payload["reply_to_message_id"] = reply_to_message_id
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        return self._call("sendMessage", payload)

    def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        reply_markup: Optional[Dict[str, object]] = None,
    ) -> Dict[str, object]:
        payload: Dict[str, object] = {"chat_id": chat_id, "message_id": message_id, "text": text}
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        return self._call("editMessageText", payload)

    def send_chat_action(self, chat_id: int, action: str = "typing") -> Dict[str, object]:
        return self._call("sendChatAction", {"chat_id": chat_id, "action": action})

    def send_document(
        self,
        chat_id: int,
        file_path: Path,
        caption: str = "",
        reply_to_message_id: Optional[int] = None,
        disable_notification: bool = True,
    ) -> Dict[str, object]:
        payload: Dict[str, object] = {
            "chat_id": str(chat_id),
            "disable_notification": "true" if disable_notification else "false",
        }
        if caption:
            payload["caption"] = caption
        if reply_to_message_id:
            payload["reply_to_message_id"] = str(reply_to_message_id)
        mime_type = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
        return self._call_multipart(
            "sendDocument",
            payload=payload,
            file_field="document",
            file_name=file_path.name,
            file_bytes=file_path.read_bytes(),
            mime_type=mime_type,
        )

    def set_message_reaction(self, chat_id: int, message_id: int, emoji: str) -> Dict[str, object]:
        payload = {
            "chat_id": chat_id,
            "message_id": message_id,
            "reaction": [{"type": "emoji", "emoji": emoji}],
            "is_big": False,
        }
        return self._call("setMessageReaction", payload)

    def answer_callback_query(self, callback_query_id: str, text: str = "") -> Dict[str, object]:
        payload: Dict[str, object] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text
        return self._call("answerCallbackQuery", payload)

    def get_file(self, file_id: str) -> Dict[str, object]:
        return dict(self._call("getFile", {"file_id": file_id}))

    def download_file_bytes(self, file_path: str) -> bytes:
        normalized = str(file_path or "").lstrip("/")
        if not normalized:
            raise RuntimeError("Telegram file path is empty.")
        url = "{0}/file/bot{1}/{2}".format(BOT_API_BASE, self.settings.bot_token, normalized)
        http_request = request.Request(url=url, method="GET")
        try:
            with request.urlopen(http_request, timeout=self.settings.poll_timeout_sec + 20) as response:
                return response.read()
        except error.HTTPError as exc:
            payload_text = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError("Telegram file download failed: {0}".format(payload_text)) from exc
        except error.URLError as exc:
            raise RuntimeError("Telegram file download failed: {0}".format(exc)) from exc

    def _call(self, method: str, payload: Optional[Dict[str, object]] = None) -> object:
        url = "{0}/{1}".format(self.base_url, method)
        body = None
        headers = {"Content-Type": "application/json"}
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")

        http_request = request.Request(url=url, data=body, headers=headers, method="POST")
        try:
            with request.urlopen(http_request, timeout=self.settings.poll_timeout_sec + 10) as response:
                parsed = json.loads(response.read().decode("utf-8"))
        except error.HTTPError as exc:
            payload_text = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError("Telegram API error for {0}: {1}".format(method, payload_text)) from exc
        except error.URLError as exc:
            raise RuntimeError("Telegram API connection failed for {0}: {1}".format(method, exc)) from exc

        if not parsed.get("ok"):
            raise RuntimeError("Telegram API error for {0}: {1}".format(method, parsed))
        return parsed.get("result")

    def _call_multipart(
        self,
        method: str,
        payload: Dict[str, str],
        file_field: str,
        file_name: str,
        file_bytes: bytes,
        mime_type: str,
    ) -> object:
        boundary = "----AriBoundary{0}".format(uuid.uuid4().hex)
        body = bytearray()

        for key, value in payload.items():
            body.extend("--{0}\r\n".format(boundary).encode("utf-8"))
            body.extend(
                'Content-Disposition: form-data; name="{0}"\r\n\r\n{1}\r\n'.format(key, value).encode("utf-8")
            )

        body.extend("--{0}\r\n".format(boundary).encode("utf-8"))
        body.extend(
            (
                'Content-Disposition: form-data; name="{0}"; filename="{1}"\r\n'
                "Content-Type: {2}\r\n\r\n"
            ).format(file_field, file_name, mime_type).encode("utf-8")
        )
        body.extend(file_bytes)
        body.extend("\r\n".encode("utf-8"))
        body.extend("--{0}--\r\n".format(boundary).encode("utf-8"))

        url = "{0}/{1}".format(self.base_url, method)
        http_request = request.Request(
            url=url,
            data=bytes(body),
            headers={"Content-Type": "multipart/form-data; boundary={0}".format(boundary)},
            method="POST",
        )
        try:
            with request.urlopen(http_request, timeout=self.settings.poll_timeout_sec + 10) as response:
                parsed = json.loads(response.read().decode("utf-8"))
        except error.HTTPError as exc:
            payload_text = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError("Telegram API error for {0}: {1}".format(method, payload_text)) from exc
        except error.URLError as exc:
            raise RuntimeError("Telegram API connection failed for {0}: {1}".format(method, exc)) from exc

        if not parsed.get("ok"):
            raise RuntimeError("Telegram API error for {0}: {1}".format(method, parsed))
        return parsed.get("result")


class TelegramProgressReporter:
    def __init__(
        self,
        client: TelegramBotClient,
        chat_id: int,
        user_message_id: int,
        language: str = "ru",
        status_message_enabled: bool = True,
        status_message_id: Optional[int] = None,
    ) -> None:
        self.client = client
        self.chat_id = chat_id
        self.user_message_id = user_message_id
        self.language = language
        self.status_message_enabled = status_message_enabled
        self.state = ProgressState(language=language)
        self.state.advance(ProgressEvent("read", ""))
        self.status_message_id: Optional[int] = status_message_id

    def begin(self) -> None:
        self._set_reaction("👀")
        self.state.advance(ProgressEvent("working", ""))
        self._set_reaction("⏳")
        if self.status_message_enabled:
            if self.status_message_id is None:
                result = self.client.send_message(
                    self.chat_id,
                    self.state.render(),
                    reply_to_message_id=self.user_message_id,
                )
                self.status_message_id = int(result["message_id"])
            else:
                self._refresh()
        self.client.send_chat_action(self.chat_id, action="typing")

    def update(self, event: ProgressEvent) -> None:
        phase = (
            event.phase
            if event.phase in {"memory", "planning", "terminal", "verify", "persist", "rethink", "retry", "need_user"}
            else "working"
        )
        self.state.advance(ProgressEvent(phase=phase, detail=event.detail))
        self._refresh()

    def finish(self) -> None:
        self.state.advance(ProgressEvent("done", ""))
        self._set_reaction("✅")
        self._refresh()

    def block(self, detail: str) -> None:
        self.state.advance(ProgressEvent("blocked", detail=detail))
        self._set_reaction("⛔")
        self._refresh()

    def need_user(self, detail: str) -> None:
        self.state.advance(ProgressEvent("need_user", detail=detail))
        self._set_reaction("❓")
        self._refresh()

    def _refresh(self) -> None:
        if self.status_message_enabled and self.status_message_id is not None:
            try:
                self.client.edit_message_text(self.chat_id, self.status_message_id, self.state.render())
            except Exception:
                result = self.client.send_message(
                    self.chat_id,
                    self.state.render(),
                    reply_to_message_id=self.user_message_id,
                )
                self.status_message_id = int(result["message_id"])
        else:
            self.client.send_chat_action(self.chat_id, action="typing")

    def _set_reaction(self, emoji: str) -> None:
        try:
            self.client.set_message_reaction(self.chat_id, self.user_message_id, emoji)
        except Exception:
            pass


class TelegramAgentService:
    MAX_TELEGRAM_INGEST_BYTES = 8 * 1024 * 1024

    GREETING_PATTERNS = {
        "hi",
        "hello",
        "hey",
        "ping",
        "привет",
        "здравствуй",
        "здравствуйте",
        "добрый день",
        "доброе утро",
        "добрый вечер",
    }
    HELP_PATTERNS = {
        "/start",
        "/help",
        "help",
        "что ты умеешь",
        "что умеет агент",
        "what can you do",
        "who are you",
    }
    STATUS_PATTERNS = {
        "что ты делаешь",
        "что ты сейчас делаешь",
        "что сейчас делаешь",
        "что происходит",
        "что сейчас происходит",
        "что сейчас делаем",
        "что дальше",
        "чем занят",
        "чем ты занят",
        "почему молчишь",
        "статус",
        "what are you doing",
        "what are you doing now",
        "what is happening",
        "what's happening",
        "status",
    }
    WHY_PATTERNS = {
        "почему остановился",
        "почему задача остановилась",
        "в чем проблема",
        "в чём проблема",
        "что за проблема",
        "в чем затык",
        "в чём затык",
        "что нужно от меня",
        "why did it stop",
        "why is it blocked",
        "what do you need from me",
    }
    TRACE_PATTERNS = {
        "покажи последние шаги",
        "что было перед ошибкой",
        "покажи трейc",
        "покажи trace",
        "show recent steps",
        "show trace",
        "what happened before the error",
    }
    JOBS_PATTERNS = {
        "покажи очередь",
        "покажи задачи",
        "какие есть задачи",
        "show queue",
        "show jobs",
        "what jobs do you have",
    }
    FIRST_RUN_PATTERNS = {
        "first run",
        "first run status",
        "alpha first run",
        "первый запуск",
        "статус первого запуска",
        "alpha запуск",
    }
    PROVIDER_PATTERNS = {
        "provider doctor",
        "providers doctor",
        "provider status",
        "check providers",
        "проверь провайдеров",
        "статус провайдеров",
        "диагностика провайдеров",
    }
    PROVIDER_LIST_PATTERNS = {
        "покажи провайдеров",
        "какие есть провайдеры",
        "список провайдеров",
        "show providers",
        "list providers",
    }
    MEMORY_MENU_PATTERNS = {
        "память",
        "покажи память",
        "какая сейчас память",
        "статус памяти",
        "show memory",
        "memory status",
        "memory menu",
    }
    PAUSE_PATTERNS = {
        "/pause",
        "pause",
        "пауза",
        "приостановь",
        "поставь на паузу",
    }
    RESUME_PATTERNS = {
        "/resume",
        "resume",
        "продолжай",
        "продолжи",
        "возобнови",
    }
    STOP_PATTERNS = {
        "/stop",
        "stop",
        "стоп",
        "останови",
        "прекрати",
    }
    DOCTOR_PATTERNS = {
        "/doctor",
        "doctor",
        "runtime doctor",
        "диагностика",
        "проверь систему",
        "проверка системы",
    }
    MEMORY_REVIEW_PATTERNS = {
        "/memory_review",
        "memory review",
        "проверь память",
        "проверь переносы памяти",
        "что перенести в память",
        "что можно перенести в память",
    }
    MEMORY_APPLY_PATTERNS = {
        "/memory_apply",
        "memory apply",
        "примени память",
        "примени переносы памяти",
        "выполни переносы памяти",
    }
    PROVIDER_SIMPLE_CLEAR_PATTERNS = {
        "/provider_simple_clear",
        "clear simple task model",
        "reset simple task model",
        "сбрось модель простых задач",
        "убери модель простых задач",
        "очисти модель простых задач",
    }
    CONTINUE_EXACT_PATTERNS = {
        "дальше",
        "давай",
    }
    SOFT_PAUSE_EXACT_PATTERNS = {
        "подожди",
    }
    HARD_STOP_EXACT_PATTERNS = {
        "стой",
        "стоп",
        "не надо",
    }
    PROVIDER_ONBOARD_PATTERNS = {
        "давай добавим нового провайдера",
        "добавим нового провайдера",
    }
    WORKFLOW_MARKERS = (
        "fix",
        "build",
        "create",
        "design",
        "analyze",
        "research",
        "inspect",
        "debug",
        "run",
        "search",
        "find",
        "setup",
        "install",
        "migrate",
        "проверь",
        "исправ",
        "сделай",
        "создай",
        "добавь",
        "найди",
        "запусти",
        "исслед",
        "проанализ",
        "настрой",
        "установ",
        "мигр",
    )

    def __init__(
        self,
        agent: AriAgent,
        client: TelegramBotClient,
        attachment_extractor: Optional[AttachmentExtractor] = None,
    ) -> None:
        self.agent = agent
        self.client = client
        self.attachment_extractor = attachment_extractor or AttachmentExtractor()
        self.offset: Optional[int] = None
        self.pending_provider_onboarding: set[int] = set()

    @staticmethod
    def _compact_text(text: str) -> str:
        return " ".join(text.strip().split())

    @classmethod
    def _lookup_text(cls, text: str) -> str:
        return cls._compact_text(text).lower().rstrip("!?.,:;")

    @classmethod
    def _match_alias_argument(cls, text: str, patterns: set[str]) -> Optional[str]:
        compact = cls._compact_text(text).rstrip("!?.,:;")
        lookup = compact.lower()
        for pattern in sorted(patterns, key=len, reverse=True):
            if lookup == pattern:
                return ""
            prefix = "{0} ".format(pattern)
            if lookup.startswith(prefix):
                return compact[len(pattern) :].strip()
        return None

    @classmethod
    def _matches_alias(cls, text: str, patterns: set[str]) -> bool:
        return cls._match_alias_argument(text, patterns) is not None

    @classmethod
    def _extract_provider_simple_override(cls, text: str) -> Optional[tuple[str, str]]:
        compact = cls._compact_text(text).rstrip("!?.,:;")
        lookup = compact.lower()
        prefixes = (
            "для простых задач используй ",
            "простые задачи через ",
            "use ",
            "route simple tasks to ",
        )
        payload = ""
        for prefix in prefixes:
            if not lookup.startswith(prefix):
                continue
            if prefix == "use " and not lookup.endswith(" for simple tasks"):
                continue
            if prefix == "use ":
                payload = compact[len(prefix) : -len(" for simple tasks")].strip()
            else:
                payload = compact[len(prefix) :].strip()
            break
        if not payload:
            return None
        parts = payload.split()
        if len(parts) < 2:
            return None
        return parts[0], " ".join(parts[1:]).strip()

    @classmethod
    def _extract_simple_model_switch_payload(cls, text: str) -> Optional[str]:
        compact = cls._compact_text(text).rstrip("!?.,:;")
        lookup = compact.lower()
        prefixes = (
            "смени модель на ",
            "переключи модель на ",
            "switch model to ",
            "change model to ",
        )
        for prefix in prefixes:
            if lookup.startswith(prefix):
                payload = compact[len(prefix) :].strip()
                return payload or None
        return None

    @classmethod
    def _extract_provider_delete(cls, text: str) -> Optional[str]:
        compact = cls._compact_text(text).rstrip("!?.,:;")
        lookup = compact.lower()
        prefixes = (
            "удали провайдера ",
            "delete provider ",
            "remove provider ",
        )
        for prefix in prefixes:
            if lookup.startswith(prefix):
                payload = compact[len(prefix) :].strip()
                return payload or None
        return None

    @classmethod
    def _extract_provider_toggle(cls, text: str) -> Optional[tuple[str, bool]]:
        compact = cls._compact_text(text).rstrip("!?.,:;")
        lookup = compact.lower()
        prefixes = (
            ("выключи провайдера ", False),
            ("отключи провайдера ", False),
            ("disable provider ", False),
            ("включи провайдера ", True),
            ("enable provider ", True),
        )
        for prefix, enabled in prefixes:
            if lookup.startswith(prefix):
                payload = compact[len(prefix) :].strip()
                if payload:
                    return payload, enabled
        return None

    @classmethod
    def _extract_provider_model_delete(cls, text: str) -> Optional[tuple[str, str]]:
        compact = cls._compact_text(text).rstrip("!?.,:;")
        lookup = compact.lower()
        prefix = "удали модель "
        marker = " из провайдера "
        if lookup.startswith(prefix) and marker in lookup:
            body = compact[len(prefix) :]
            parts = body.split(" из провайдера ", 1)
            if len(parts) == 2:
                model_name, provider_name = parts[0].strip(), parts[1].strip()
                if model_name and provider_name:
                    return provider_name, model_name
        for prefix in ("delete model ", "remove model "):
            marker = " from provider "
            if lookup.startswith(prefix) and marker in lookup:
                body = compact[len(prefix) :]
                parts = body.split(" from provider ", 1)
                if len(parts) == 2:
                    model_name, provider_name = parts[0].strip(), parts[1].strip()
                    if model_name and provider_name:
                        return provider_name, model_name
        return None

    @classmethod
    def _parse_provider_add_line(cls, text: str) -> Optional[dict]:
        compact = cls._compact_text(text).rstrip("!?.,:;")
        parts = compact.split()
        if len(parts) < 3:
            return None
        kind = parts[0].strip().lower()
        billing = parts[2].strip().lower()
        if kind not in {"ollama", "openai", "openrouter", "anthropic", "gemini", "custom"}:
            return None
        if billing not in {"local", "free", "paid"}:
            return None
        model_name = parts[1].strip()
        api_base = ""
        api_key_env = ""
        if len(parts) >= 4:
            if parts[3].startswith("http://") or parts[3].startswith("https://"):
                api_base = parts[3].strip()
                if len(parts) >= 5:
                    api_key_env = parts[4].strip()
            else:
                api_key_env = parts[3].strip()

        if kind == "ollama" and billing == "local":
            spec = provider_bootstrap_spec("ollama-local")
        elif kind == "gemini" and billing == "free":
            spec = provider_bootstrap_spec("gemini-free")
        elif kind == "openrouter" and billing == "free":
            spec = provider_bootstrap_spec("openrouter-free")
        elif kind == "openai" and billing == "paid":
            spec = provider_bootstrap_spec("openai-premium")
        else:
            local = billing == "local"
            paid = billing == "paid"
            spec = {
                "name": kind,
                "kind": kind,
                "model": model_name,
                "local": local,
                "paid": paid,
                "reasoning": "low" if local else "high" if paid else "medium",
                "quality": 0.45 if local else 0.92 if paid else 0.62,
                "speed": 0.85 if local else 0.60 if paid else 0.72,
                "cost_tier": "cheap" if local or not paid else "premium",
                "rpm_limit": 30 if local else 0 if paid else 12,
                "tpm_limit": 0,
                "min_interval_sec": 0.0 if local or paid else 5.0,
                "priority": 80 if local else 60 if paid else 70,
                "api_base": {
                    "ollama": "http://127.0.0.1:11434",
                    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
                    "openai": "https://api.openai.com/v1",
                    "openrouter": "https://openrouter.ai/api/v1",
                    "anthropic": "https://api.anthropic.com",
                }.get(kind, ""),
                "api_key_env": {
                    "gemini": "GEMINI_API_KEY",
                    "openai": "OPENAI_API_KEY",
                    "openrouter": "OPENROUTER_API_KEY",
                    "anthropic": "ANTHROPIC_API_KEY",
                }.get(kind, ""),
            }
        spec["name"] = kind
        spec["kind"] = kind
        spec["model"] = model_name
        if api_base:
            spec["api_base"] = api_base
        if api_key_env:
            spec["api_key_env"] = api_key_env
        return spec

    def run_forever(self) -> None:
        while True:
            self._resume_due_jobs()
            updates = self.client.get_updates(offset=self.offset)
            if not updates:
                continue
            for update in updates:
                self.offset = int(update["update_id"]) + 1
                self._handle_update(update)

    def _handle_update(self, update: Dict[str, object]) -> None:
        callback_query = update.get("callback_query")
        if isinstance(callback_query, dict):
            self._handle_callback_query(callback_query)
            return
        message = update.get("message")
        if not isinstance(message, dict):
            return
        chat = message.get("chat", {})
        if not isinstance(chat, dict):
            return
        chat_id = int(chat["id"])
        if self.client.settings.admin_chat_id and str(chat_id) != str(self.client.settings.admin_chat_id):
            return

        caption = str(message.get("caption", "")).strip()
        document = message.get("document")
        photo = message.get("photo")
        language = "ru" if str(message.get("from", {}).get("language_code", "")).startswith("ru") else "en"

        if isinstance(document, dict):
            if self._handle_attachment_message(
                chat_id,
                int(message["message_id"]),
                file_id=str(document.get("file_id", "") or ""),
                file_name=str(document.get("file_name", "") or "telegram-document"),
                mime_type=str(document.get("mime_type", "") or ""),
                file_size=int(document.get("file_size", 0) or 0),
                caption=caption,
                language=language,
                is_photo=False,
            ):
                return
        if isinstance(photo, list) and photo:
            best_photo = max(
                [item for item in photo if isinstance(item, dict)],
                key=lambda item: int(item.get("file_size", 0) or 0),
                default=None,
            )
            if best_photo and self._handle_attachment_message(
                chat_id,
                int(message["message_id"]),
                file_id=str(best_photo.get("file_id", "") or ""),
                file_name="telegram-photo.jpg",
                mime_type="image/jpeg",
                file_size=int(best_photo.get("file_size", 0) or 0),
                caption=caption,
                language=language,
                is_photo=True,
            ):
                return

        text = str(message.get("text", "")).strip()
        if not text:
            return
        directive_reply = self._handle_directive(chat_id, int(message["message_id"]), text, language)
        if directive_reply:
            return
        direct_reply = self._direct_reply(text, language, chat_id=chat_id)
        if direct_reply:
            self.client.send_message(chat_id, direct_reply, reply_to_message_id=int(message["message_id"]))
            return
        self.agent.auto_remember_facts_from_text(
            text,
            source="telegram-user",
            metadata={
                "chat_id": chat_id,
                "language": language,
                "message_id": int(message["message_id"]),
            },
        )

        use_progress = self._should_show_progress(text)
        reporter: Optional[TelegramProgressReporter] = None
        if use_progress:
            reporter = TelegramProgressReporter(
                self.client,
                chat_id=chat_id,
                user_message_id=int(message["message_id"]),
                language=language,
                status_message_enabled=self.client.settings.status_message,
            )
            reporter.begin()
        else:
            self.client.send_chat_action(chat_id, action="typing")

        try:
            if self.client.settings.auto_execute and not getattr(self.client.settings, "inline_execution", True):
                metadata = {
                    "source": "telegram",
                    "chat_id": chat_id,
                    "language": language,
                    "user_message_id": int(message["message_id"]),
                }
                if reporter and reporter.status_message_id:
                    metadata["status_message_id"] = int(reporter.status_message_id)
                job = self.agent.create_job(
                    text,
                    metadata=metadata,
                )
                if not (reporter and reporter.status_message_id):
                    reply = self._queued_text(job.summary, language=language)
                    self.client.send_message(chat_id, reply, reply_to_message_id=int(message["message_id"]))
                return
            emitter = ProgressEmitter(reporter.update if reporter else None)
            report = self.agent.run(
                text,
                execute=self.client.settings.auto_execute,
                resolve=bool(self.client.settings.auto_execute and use_progress),
                progress_emitter=emitter,
                job_metadata={
                    "source": "telegram",
                    "chat_id": chat_id,
                    "language": language,
                    "user_message_id": int(message["message_id"]),
                },
            )
            if reporter:
                if report.final_status == "need_user":
                    reporter.need_user(report.need_user_reason or report.need_user_step_title or "need user")
                else:
                    reporter.finish()
            answer = self._format_answer(report, language=language)
            self.client.send_message(chat_id, answer, reply_to_message_id=int(message["message_id"]))
        except Exception as exc:  # noqa: BLE001
            if reporter:
                reporter.block(str(exc))
            self.client.send_message(
                chat_id,
                self._blocked_text(language, str(exc)),
                reply_to_message_id=int(message["message_id"]),
                disable_notification=False,
            )

    def _handle_attachment_message(
        self,
        chat_id: int,
        message_id: int,
        *,
        file_id: str,
        file_name: str,
        mime_type: str,
        file_size: int,
        caption: str,
        language: str,
        is_photo: bool,
    ) -> bool:
        file_id = file_id.strip()
        file_name = file_name.strip() or ("telegram-photo.jpg" if is_photo else "telegram-document")
        mime_type = mime_type.strip().lower()
        if not file_id:
            return False
        attachment_kind = self.attachment_extractor.supported_kind(file_name, mime_type, is_photo=is_photo)
        if not attachment_kind:
            reply = (
                "Пока умею принимать из Telegram текст, markdown, code, PDF, DOCX и картинки для OCR. "
                "Этот тип файла пока не поддержан."
                if language == "ru"
                else "For now I can ingest text, markdown, code, PDF, DOCX, and OCR-friendly images from Telegram. "
                "This file type is not supported yet."
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True
        if file_size and file_size > self.MAX_TELEGRAM_INGEST_BYTES:
            limit_mb = int(self.MAX_TELEGRAM_INGEST_BYTES / (1024 * 1024))
            reply = (
                "Файл слишком большой для Telegram-ingest в alpha. Лимит сейчас около {0} MB.".format(limit_mb)
                if language == "ru"
                else "This file is too large for alpha Telegram ingest. The current limit is about {0} MB.".format(limit_mb)
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True

        self.client.send_chat_action(chat_id, action="typing")
        try:
            file_info = self.client.get_file(file_id)
            remote_path = str(file_info.get("file_path", "") or "").strip()
            content_bytes = self.client.download_file_bytes(remote_path)
            extraction = self.attachment_extractor.extract(
                file_name,
                mime_type,
                content_bytes,
                is_photo=is_photo,
            )
            title = self._document_title(caption, file_name)
            chunk_count = self.agent.ingest_document(
                title=title,
                content=extraction.text,
                source="telegram:{0}".format(file_name),
            )
        except Exception as exc:  # noqa: BLE001
            reply = (
                "Не удалось загрузить документ в knowledge memory: {0}".format(exc)
                if language == "ru"
                else "I could not ingest the document into knowledge memory: {0}".format(exc)
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id, disable_notification=False)
            return True

        reply = (
            "Файл загружен в knowledge memory: {0}\nТип: {1}\nЧанков: {2}\nПревью: {3}".format(
                title,
                extraction.kind,
                chunk_count,
                extraction.preview or "-",
            )
            if language == "ru"
            else "Attachment ingested into knowledge memory: {0}\nType: {1}\nChunks: {2}\nPreview: {3}".format(
                title,
                extraction.kind,
                chunk_count,
                extraction.preview or "-",
            )
        )
        self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
        return True

    @staticmethod
    def _document_title(caption: str, file_name: str) -> str:
        cleaned_caption = " ".join(caption.strip().split())
        prefixes = (
            "remember this:",
            "save this:",
            "index this:",
            "ingest:",
            "запомни это:",
            "сохрани это:",
            "индексируй это:",
            "загрузи:",
        )
        lowered = cleaned_caption.lower()
        for prefix in prefixes:
            if lowered.startswith(prefix):
                candidate = cleaned_caption[len(prefix) :].strip()
                if candidate:
                    return candidate[:120]
        if cleaned_caption:
            return cleaned_caption[:120]
        return Path(file_name).stem[:120] or "Telegram document"

    def _handle_callback_query(self, callback_query: Dict[str, object]) -> None:
        data = str(callback_query.get("data", "") or "").strip()
        callback_id = str(callback_query.get("id", "") or "")
        message = callback_query.get("message")
        if not isinstance(message, dict):
            if callback_id:
                self.client.answer_callback_query(callback_id, text="Missing message")
            return
        chat = message.get("chat", {})
        if not isinstance(chat, dict):
            if callback_id:
                self.client.answer_callback_query(callback_id, text="Missing chat")
            return
        chat_id = int(chat.get("id", 0) or 0)
        message_id = int(message.get("message_id", 0) or 0)
        language = "ru" if str(callback_query.get("from", {}).get("language_code", "")).startswith("ru") else "en"
        if data.startswith("mm:"):
            handled, notice = self._handle_memory_menu_callback(chat_id, message_id, data, language)
        else:
            handled, notice = self._handle_provider_menu_callback(chat_id, message_id, data, language)
        if callback_id:
            self.client.answer_callback_query(callback_id, text=notice if handled else "Unsupported action")

    def _resume_due_jobs(self) -> None:
        if not self.client.settings.auto_execute:
            return
        if not getattr(self.client.settings, "resume_jobs", True):
            return
        reports = self.agent.resume_due_jobs(limit=3, execute=self.client.settings.auto_execute)
        for job, report in reports:
            self.notify_job_report(job, report, resumed=True)

    def notify_job_report(
        self,
        job,
        report: RunReport,
        resumed: bool = False,
        reporter: Optional[TelegramProgressReporter] = None,
    ) -> None:
        chat_id = int(job.metadata.get("chat_id", 0) or 0)
        language = str(job.metadata.get("language", "ru") or "ru")
        user_message_id = int(job.metadata.get("user_message_id", 0) or 0)
        if not chat_id:
            return
        if resumed:
            resume_reason = str(job.metadata.get("resume_reason", "")).strip()
            if resume_reason == "stale_heartbeat":
                resume_notice = (
                    "Возобновляю задачу после остановки на прошлом шаге."
                    if language == "ru"
                    else "Resuming the task after it stopped on the previous step."
                )
            else:
                resume_notice = (
                    "Продолжаю ранее начатую задачу после перезапуска."
                    if language == "ru"
                    else "Resuming the task after restart."
                )
            self.client.send_message(chat_id, resume_notice, disable_notification=True)
        if reporter:
            if report.final_status == "need_user":
                reporter.need_user(report.need_user_reason or report.need_user_step_title or "need user")
            elif report.final_status in {"paused", "stopped"}:
                reporter.block(report.final_status)
            else:
                reporter.finish()
        elif user_message_id:
            reaction = "✅"
            if report.final_status == "need_user":
                reaction = "❓"
            elif report.final_status in {"paused", "stopped"}:
                reaction = "⛔"
            try:
                self.client.set_message_reaction(chat_id, user_message_id, reaction)
            except Exception:
                pass
        answer = self._format_answer(report, language=language)
        self.client.send_message(
            chat_id,
            answer,
            reply_to_message_id=user_message_id or None,
            disable_notification=report.final_status != "need_user",
        )

    def progress_reporter_for_job(self, job) -> Optional[TelegramProgressReporter]:
        chat_id = int(job.metadata.get("chat_id", 0) or 0)
        user_message_id = int(job.metadata.get("user_message_id", 0) or 0)
        if not chat_id or not user_message_id:
            return None
        status_message_id = int(job.metadata.get("status_message_id", 0) or 0) or None
        language = str(job.metadata.get("language", "ru") or "ru")
        return TelegramProgressReporter(
            client=self.client,
            chat_id=chat_id,
            user_message_id=user_message_id,
            language=language,
            status_message_enabled=self.client.settings.status_message,
            status_message_id=status_message_id,
        )

    @staticmethod
    def _extract_memory_pin(text: str) -> Optional[str]:
        stripped = text.strip()
        lowered = stripped.lower()
        prefixes = (
            "remember this:",
            "save this:",
            "index this:",
            "запомни это:",
            "сохрани это:",
            "индексируй это:",
        )
        for prefix in prefixes:
            if lowered.startswith(prefix):
                return stripped[len(prefix) :].strip()
        return None

    @staticmethod
    def _extract_fact_pin(text: str) -> Optional[tuple[str, str]]:
        stripped = text.strip()
        lowered = stripped.lower()
        prefixes = (
            "remember fact:",
            "save fact:",
            "запомни факт:",
            "сохрани факт:",
        )
        payload = ""
        for prefix in prefixes:
            if lowered.startswith(prefix):
                payload = stripped[len(prefix) :].strip()
                break
        if not payload:
            return None
        for separator in (":", "=", "-", "—"):
            if separator not in payload:
                continue
            key, value = payload.split(separator, 1)
            key = " ".join(key.strip().split())
            value = " ".join(value.strip().split())
            if key and value:
                return key, value
        return None

    def _handle_directive(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        language: str,
    ) -> bool:
        quick_reply = self._handle_quick_human_directive(chat_id, message_id, text, language)
        if quick_reply:
            return True
        control_reply = self._handle_control_directive(chat_id, message_id, text, language)
        if control_reply:
            return True
        fact_pin = self._extract_fact_pin(text)
        if fact_pin:
            self.client.send_chat_action(chat_id, action="typing")
            self.agent.remember_fact(
                fact_pin[0],
                fact_pin[1],
                source="telegram-fact",
                metadata={"chat_id": chat_id, "message_id": message_id, "manual": True},
            )
            reply = (
                "Сохранено в fact memory: {0} -> {1}".format(fact_pin[0], fact_pin[1])
                if language == "ru"
                else "Stored in fact memory: {0} -> {1}".format(fact_pin[0], fact_pin[1])
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True
        pin = self._extract_memory_pin(text)
        if pin:
            self.client.send_chat_action(chat_id, action="typing")
            chunks = self.agent.remember_this(pin, title="Telegram memory", source="telegram")
            reply = (
                "Сохранено в knowledge memory. Чанков: {0}".format(chunks)
                if language == "ru"
                else "Stored in knowledge memory. Chunks: {0}".format(chunks)
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True

        lesson_prefixes = ("запомни урок:", "remember lesson:")
        lowered_text = text.strip().lower()
        for prefix in lesson_prefixes:
            if lowered_text.startswith(prefix):
                body = text.strip()[len(prefix) :].strip()
                parsed = self._parse_lesson_body(body)
                if parsed:
                    self.client.send_chat_action(chat_id, action="typing")
                    chunks = self.agent.remember_lesson(
                        topic=parsed["topic"],
                        do_steps=parsed["do_steps"],
                        avoid_steps=parsed["avoid_steps"],
                        summary=parsed["summary"],
                        source="telegram-lesson",
                    )
                    reply = (
                        "Урок сохранён. Чанков: {0}".format(chunks)
                        if language == "ru"
                        else "Lesson stored. Chunks: {0}".format(chunks)
                    )
                    self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
                    return True

        if self._matches_alias(text, self.PROVIDER_SIMPLE_CLEAR_PATTERNS):
            self.client.send_chat_action(chat_id, action="typing")
            self.agent.clear_simple_task_model()
            reply = (
                "Override-модель для простых задач очищена."
                if language == "ru"
                else "The simple-task model override was cleared."
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True
        override = self._extract_provider_simple_override(text)
        if override:
            self.client.send_chat_action(chat_id, action="typing")
            provider_name, model_name = override
            provider = next((item for item in self.agent.list_providers() if item.name == provider_name), None)
            if not provider or not any(model.name == model_name for model in provider.models):
                reply = (
                    "Не вижу такую пару provider/model. Сначала проверь `/provider_doctor` или `provider-list`."
                    if language == "ru"
                    else "I cannot find that provider/model pair. Check `/provider_doctor` or `provider-list` first."
                )
                self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
                return True
            self.agent.set_simple_task_model(provider_name, model_name)
            reply = (
                "Для простых задач назначена модель {0}/{1}.".format(provider_name, model_name)
                if language == "ru"
                else "Set {0}/{1} as the model for simple tasks.".format(provider_name, model_name)
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True
        lowered = self._lookup_text(text)
        if lowered.startswith("/provider_simple"):
            self.client.send_chat_action(chat_id, action="typing")
            parts = self._compact_text(text).split()
            if len(parts) < 3:
                reply = (
                    "Используй `/provider_simple <provider> <model>`."
                    if language == "ru"
                    else "Use `/provider_simple <provider> <model>`."
                )
                self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
                return True
            provider_name = parts[1].strip()
            model_name = " ".join(parts[2:]).strip()
            provider = next((item for item in self.agent.list_providers() if item.name == provider_name), None)
            if not provider or not any(model.name == model_name for model in provider.models):
                reply = (
                    "Не вижу такую пару provider/model. Сначала проверь `/provider_doctor` или `provider-list`."
                    if language == "ru"
                    else "I cannot find that provider/model pair. Check `/provider_doctor` or `provider-list` first."
                )
                self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
                return True
            self.agent.set_simple_task_model(provider_name, model_name)
            reply = (
                "Для простых задач назначена модель {0}/{1}.".format(provider_name, model_name)
                if language == "ru"
                else "Set {0}/{1} as the model for simple tasks.".format(provider_name, model_name)
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True
        if lowered.startswith("/provider_bootstrap"):
            self.client.send_chat_action(chat_id, action="typing")
            parts = text.strip().split()
            preset = parts[1].strip() if len(parts) > 1 else ""
            if preset not in {"ollama-local", "gemini-free", "openrouter-free", "openai-premium"}:
                reply = (
                    "Укажи пресет: `/provider_bootstrap ollama-local`, `/provider_bootstrap gemini-free`, `/provider_bootstrap openrouter-free` или `/provider_bootstrap openai-premium`."
                    if language == "ru"
                    else "Specify a preset: `/provider_bootstrap ollama-local`, `/provider_bootstrap gemini-free`, `/provider_bootstrap openrouter-free`, or `/provider_bootstrap openai-premium`."
                )
                self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
                return True
            spec = provider_bootstrap_spec(preset)
            self.agent.add_provider(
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
            reply = (
                "Пресет провайдера сохранён: {0}/{1}.\nПроверь стек через `/provider_doctor`.".format(
                    spec["name"], spec["model"]
                )
                if language == "ru"
                else "Provider preset saved: {0}/{1}.\nCheck the stack with `/provider_doctor`.".format(
                    spec["name"], spec["model"]
                )
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True
        if self._matches_alias(text, self.MEMORY_REVIEW_PATTERNS):
            session_id = self._latest_session_id_for_chat(chat_id)
            suggestions = self.agent.review_memory_policy(session_id=session_id)
            if not suggestions:
                reply = "Подходящих переносов памяти сейчас нет." if language == "ru" else "No memory moves are suggested right now."
            else:
                preview = suggestions[:5]
                lines = [
                    "- {0} -> {1}: {2}".format(item.source_layer, item.target_layer, item.reason)
                    for item in preview
                ]
                reply = (
                    "Рекомендации по памяти:\n{0}".format("\n".join(lines))
                    if language == "ru"
                    else "Memory suggestions:\n{0}".format("\n".join(lines))
                )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True

        if self._matches_alias(text, self.MEMORY_APPLY_PATTERNS):
            session_id = self._latest_session_id_for_chat(chat_id)
            applied = self.agent.apply_memory_policy(session_id=session_id, archive_limit=3)
            if not applied:
                reply = "Безопасных автоматических переносов не найдено." if language == "ru" else "No safe automatic memory moves were found."
            else:
                reply = (
                    "Выполнено:\n{0}".format("\n".join("- {0}".format(item) for item in applied))
                    if language == "ru"
                    else "Applied:\n{0}".format("\n".join("- {0}".format(item) for item in applied))
                )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True

        flush_summary = self._extract_memory_flush(text)
        if flush_summary is not None:
            self.client.send_chat_action(chat_id, action="typing")
            job = self.agent.latest_job(source="telegram", chat_id=chat_id)
            if not job or not getattr(job, "session_id", ""):
                reply = (
                    "Не вижу активной или недавней сессии, которую можно перенести в long-term memory."
                    if language == "ru"
                    else "I cannot find a recent session to flush into long-term memory."
                )
                self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
                return True
            promoted, used_summary, flushed = self.agent.flush_session(job.session_id, outcome_summary=flush_summary)
            if flushed:
                reply = (
                    "Короткая память очищена и перенесена в long-term memory.\n"
                    "Итог: {0}\n"
                    "Сохранено записей: {1}".format(used_summary, promoted)
                    if language == "ru"
                    else "Short-term memory was flushed into long-term memory.\n"
                    "Summary: {0}\n"
                    "Stored records: {1}".format(used_summary, promoted)
                )
            else:
                reply = (
                    "Короткая память этой сессии уже пуста или была перенесена раньше.\n"
                    "Итог: {0}".format(used_summary)
                    if language == "ru"
                    else "This session short-term memory is already empty or was flushed earlier.\n"
                    "Summary: {0}".format(used_summary)
                )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True

        return False

    def _handle_quick_human_directive(self, chat_id: int, message_id: int, text: str, language: str) -> bool:
        normalized = self._lookup_text(text)
        if normalized in self.PROVIDER_LIST_PATTERNS:
            self.client.send_chat_action(chat_id, action="typing")
            self.client.send_message(
                chat_id,
                self._format_provider_inventory(language),
                reply_to_message_id=message_id,
                reply_markup=self._provider_list_markup(language),
            )
            return True
        if normalized in self.MEMORY_MENU_PATTERNS:
            self.client.send_chat_action(chat_id, action="typing")
            self.client.send_message(
                chat_id,
                self._memory_menu_text(chat_id, language),
                reply_to_message_id=message_id,
                reply_markup=self._memory_menu_markup(language),
            )
            return True
        if normalized in self.CONTINUE_EXACT_PATTERNS:
            job = self.agent.latest_job(source="telegram", chat_id=chat_id)
            if not job:
                reply = "Активных задач пока нет." if language == "ru" else "There are no tracked jobs yet."
                self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
                return True
            if getattr(job, "status", "") in {"paused", "need_user", "stopped"}:
                return self._handle_control_directive(chat_id, message_id, "/resume", language)
            snapshot = self.agent.job_status_snapshot(job)
            reply = (
                "Продолжаю текущую задачу.\n\n{0}".format(self._format_status(snapshot, language))
                if language == "ru"
                else "Continuing the current task.\n\n{0}".format(self._format_status(snapshot, language))
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True
        if normalized in self.SOFT_PAUSE_EXACT_PATTERNS:
            return self._handle_control_directive(chat_id, message_id, "/pause", language)
        if normalized in self.HARD_STOP_EXACT_PATTERNS:
            return self._handle_control_directive(chat_id, message_id, "/stop", language)
        if normalized in self.PROVIDER_ONBOARD_PATTERNS:
            self.pending_provider_onboarding.add(chat_id)
            self.client.send_chat_action(chat_id, action="typing")
            reply = (
                "Ок. Пришли одной строкой: `kind model local/free/paid api_base(optional) api_key_env(optional)`.\n"
                "Примеры:\n"
                "- `ollama gemma3:4b local http://127.0.0.1:11434`\n"
                "- `gemini gemini-3.5-flash free https://generativelanguage.googleapis.com/v1beta/openai GEMINI_API_KEY`\n"
                "- `openai gpt-5 paid https://api.openai.com/v1 OPENAI_API_KEY`\n"
                "Или используй готовый пресет: `/provider_bootstrap gemini-free`."
                if language == "ru"
                else "Okay. Send one line in this format: `kind model local/free/paid api_base(optional) api_key_env(optional)`.\n"
                "Examples:\n"
                "- `ollama gemma3:4b local http://127.0.0.1:11434`\n"
                "- `gemini gemini-3.5-flash free https://generativelanguage.googleapis.com/v1beta/openai GEMINI_API_KEY`\n"
                "- `openai gpt-5 paid https://api.openai.com/v1 OPENAI_API_KEY`\n"
                "Or use a preset: `/provider_bootstrap gemini-free`."
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True
        delete_provider = self._extract_provider_delete(text)
        if delete_provider:
            self.client.send_chat_action(chat_id, action="typing")
            removed = self.agent.remove_provider(delete_provider)
            reply = (
                "Провайдер удалён: {0}".format(delete_provider)
                if removed and language == "ru"
                else "Provider removed: {0}".format(delete_provider)
                if removed
                else "Не вижу такого провайдера."
                if language == "ru"
                else "I cannot find that provider."
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True
        delete_model = self._extract_provider_model_delete(text)
        if delete_model:
            self.client.send_chat_action(chat_id, action="typing")
            provider_name, model_name = delete_model
            removed = self.agent.remove_provider_model(provider_name, model_name)
            reply = (
                "Модель удалена: {0}/{1}".format(provider_name, model_name)
                if removed and language == "ru"
                else "Model removed: {0}/{1}".format(provider_name, model_name)
                if removed
                else "Не вижу такую пару provider/model."
                if language == "ru"
                else "I cannot find that provider/model pair."
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True
        provider_toggle = self._extract_provider_toggle(text)
        if provider_toggle:
            self.client.send_chat_action(chat_id, action="typing")
            provider_name, enabled = provider_toggle
            changed = self.agent.set_provider_enabled(provider_name, enabled)
            reply = (
                ("Провайдер включён: {0}" if enabled else "Провайдер выключен: {0}").format(provider_name)
                if changed and language == "ru"
                else ("Provider enabled: {0}" if enabled else "Provider disabled: {0}").format(provider_name)
                if changed
                else "Не вижу такого провайдера."
                if language == "ru"
                else "I cannot find that provider."
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True
        if chat_id in self.pending_provider_onboarding:
            spec = self._parse_provider_add_line(text)
            self.client.send_chat_action(chat_id, action="typing")
            if not spec:
                reply = (
                    "Не понял строку провайдера. Формат такой: `kind model local/free/paid api_base(optional) api_key_env(optional)`."
                    if language == "ru"
                    else "I could not parse the provider line. Use: `kind model local/free/paid api_base(optional) api_key_env(optional)`."
                )
                self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
                return True
            self.pending_provider_onboarding.discard(chat_id)
            self.agent.add_provider(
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
            reply = (
                "Провайдер сохранён: {0}/{1}.\nПроверь стек через `/provider_doctor`.".format(spec["name"], spec["model"])
                if language == "ru"
                else "Provider saved: {0}/{1}.\nCheck the stack with `/provider_doctor`.".format(spec["name"], spec["model"])
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True
        model_switch = self._extract_simple_model_switch_payload(text)
        if model_switch:
            self.client.send_chat_action(chat_id, action="typing")
            return self._handle_primary_model_switch(chat_id, message_id, model_switch, language)
        return False

    def _handle_primary_model_switch(self, chat_id: int, message_id: int, payload: str, language: str) -> bool:
        providers = self.agent.list_providers()
        if not providers:
            reply = (
                "Пока нет зарегистрированных провайдеров. Сначала добавь хотя бы один через `/provider_bootstrap ...`."
                if language == "ru"
                else "No providers are registered yet. Add one first with `/provider_bootstrap ...`."
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True

        compact = self._compact_text(payload)
        provider_name = ""
        model_name = ""

        if "/" in compact:
            first, rest = compact.split("/", 1)
            if any(provider.name == first.strip() for provider in providers):
                provider_name = first.strip()
                model_name = rest.strip()

        if not provider_name:
            parts = compact.split()
            if parts and any(provider.name == parts[0] for provider in providers) and len(parts) >= 2:
                provider_name = parts[0]
                model_name = " ".join(parts[1:]).strip()

        if provider_name:
            provider = next((item for item in providers if item.name == provider_name), None)
            if not provider or not any(model.name == model_name for model in provider.models):
                reply = (
                    "Не вижу такую пару provider/model. Проверь `/provider_doctor`."
                    if language == "ru"
                    else "I cannot find that provider/model pair. Check `/provider_doctor`."
                )
                self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
                return True
            self.agent.set_primary_model(provider_name, model_name)
            reply = (
                "Основную модель переключил на {0}/{1}.".format(provider_name, model_name)
                if language == "ru"
                else "Switched the primary model to {0}/{1}.".format(provider_name, model_name)
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True

        matches = []
        for provider in providers:
            for model in provider.models:
                if model.name == compact:
                    matches.append((provider.name, model.name))

        if len(matches) == 1:
            selected_provider, selected_model = matches[0]
            self.agent.set_primary_model(selected_provider, selected_model)
            reply = (
                "Основную модель переключил на {0}/{1}.".format(selected_provider, selected_model)
                if language == "ru"
                else "Switched the primary model to {0}/{1}.".format(selected_provider, selected_model)
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True

        if len(matches) > 1:
            reply = (
                "Нашёл несколько провайдеров с такой моделью. Напиши точнее: `смени модель на <provider> <model>`."
                if language == "ru"
                else "I found multiple providers with that model. Please be more specific: `switch model to <provider> <model>`."
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True

        reply = (
            "Такую модель среди зарегистрированных провайдеров не вижу. Проверь `/provider_doctor`."
            if language == "ru"
            else "I cannot find that model among registered providers. Check `/provider_doctor`."
        )
        self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
        return True

    def _format_provider_inventory(self, language: str) -> str:
        providers = self.agent.list_providers()
        overrides = self.agent.list_task_model_overrides()
        if not providers:
            return "Провайдеров пока нет." if language == "ru" else "No providers are configured yet."
        lines = ["Провайдеры:" if language == "ru" else "Providers:"]
        for provider in providers:
            state = "on" if getattr(provider, "enabled", True) else "off"
            models = ", ".join(model.name for model in provider.models) or "-"
            if language == "ru":
                lines.append(
                    "- {0} [{1}] kind={2} local={3} paid={4} models={5}".format(
                        provider.name,
                        state,
                        provider.kind,
                        provider.local,
                        provider.paid,
                        models,
                    )
                )
            else:
                lines.append(
                    "- {0} [{1}] kind={2} local={3} paid={4} models={5}".format(
                        provider.name,
                        state,
                        provider.kind,
                        provider.local,
                        provider.paid,
                        models,
                    )
                )
        if overrides:
            lines.append("Привязки:" if language == "ru" else "Overrides:")
            for key, value in sorted(overrides.items()):
                lines.append("- {0}: {1}/{2}".format(key, value.get("provider_name", "-"), value.get("model_name", "-")))
        return "\n".join(lines)

    def _provider_list_markup(self, language: str) -> Dict[str, object]:
        providers = self.agent.list_providers()
        rows = []
        for provider in providers[:12]:
            status_icon = "🟢" if getattr(provider, "enabled", True) else "⚫"
            rows.append(
                [
                    {
                        "text": "{0} {1}".format(status_icon, provider.name),
                        "callback_data": "pm:show:{0}".format(provider.name),
                    }
                ]
            )
        rows.append(
            [
                {"text": "Обновить" if language == "ru" else "Refresh", "callback_data": "pm:list"},
            ]
        )
        return {"inline_keyboard": rows}

    def _memory_menu_text(
        self,
        chat_id: int,
        language: str,
        suggestions: Optional[List[object]] = None,
        banner: str = "",
    ) -> str:
        job = self.agent.latest_job(source="telegram", chat_id=chat_id)
        session_id = getattr(job, "session_id", "") if job else ""
        if suggestions is None:
            suggestions = self.agent.review_memory_policy(session_id=str(session_id).strip() or None)
        lines = ["Память:" if language == "ru" else "Memory:"]
        if job and str(session_id).strip():
            lines.append(
                (
                    "Сессия: {0}\nЗадача: {1}\nСтатус: {2}".format(
                        session_id,
                        getattr(job, "summary", "") or getattr(job, "task", ""),
                        getattr(job, "status", ""),
                    )
                    if language == "ru"
                    else "Session: {0}\nTask: {1}\nStatus: {2}".format(
                        session_id,
                        getattr(job, "summary", "") or getattr(job, "task", ""),
                        getattr(job, "status", ""),
                    )
                )
            )
        else:
            lines.append(
                "Активной сессии сейчас нет." if language == "ru" else "There is no active session right now."
            )
        if suggestions:
            lines.append("Что можно сделать:" if language == "ru" else "Suggested moves:")
            for item in suggestions[:3]:
                lines.append(
                    "- {0} -> {1}: {2}".format(
                        getattr(item, "source_layer", "?"),
                        getattr(item, "target_layer", "?"),
                        self._limit_text(str(getattr(item, "reason", "") or ""), limit=120),
                    )
                )
        else:
            lines.append(
                "Сейчас безопасных переносов не видно." if language == "ru" else "No safe memory moves are suggested right now."
            )
        if banner:
            lines.append("")
            lines.append(("Последнее действие: {0}".format(banner)) if language == "ru" else "Last action: {0}".format(banner))
        return "\n".join(lines)

    def _memory_menu_markup(self, language: str) -> Dict[str, object]:
        return {
            "inline_keyboard": [
                [
                    {
                        "text": "Проверить" if language == "ru" else "Review",
                        "callback_data": "mm:review",
                    },
                    {
                        "text": "Применить" if language == "ru" else "Apply",
                        "callback_data": "mm:apply",
                    },
                ],
                [
                    {
                        "text": "Очистить short" if language == "ru" else "Flush short",
                        "callback_data": "mm:flush",
                    },
                    {
                        "text": "Обновить" if language == "ru" else "Refresh",
                        "callback_data": "mm:show",
                    },
                ],
            ]
        }

    def _provider_detail_text(self, provider_name: str, language: str) -> str:
        provider = next((item for item in self.agent.list_providers() if item.name == provider_name), None)
        if not provider:
            return "Провайдер не найден." if language == "ru" else "Provider not found."
        overrides = self.agent.list_task_model_overrides()
        lines = [
            (
                "Провайдер: {0}\nСостояние: {1}\nKind: {2}\nlocal={3} paid={4}\napi_base={5}".format(
                    provider.name,
                    "on" if getattr(provider, "enabled", True) else "off",
                    provider.kind,
                    provider.local,
                    provider.paid,
                    provider.api_base or "-",
                )
                if language == "ru"
                else "Provider: {0}\nState: {1}\nKind: {2}\nlocal={3} paid={4}\napi_base={5}".format(
                    provider.name,
                    "on" if getattr(provider, "enabled", True) else "off",
                    provider.kind,
                    provider.local,
                    provider.paid,
                    provider.api_base or "-",
                )
            )
        ]
        if provider.models:
            lines.append("Модели:" if language == "ru" else "Models:")
            for index, model in enumerate(provider.models):
                roles = []
                if overrides.get("primary", {}) == {"provider_name": provider.name, "model_name": model.name}:
                    roles.append("primary")
                if overrides.get("simple", {}) == {"provider_name": provider.name, "model_name": model.name}:
                    roles.append("simple")
                suffix = " [{0}]".format(", ".join(roles)) if roles else ""
                lines.append("- {0}. {1}{2}".format(index + 1, model.name, suffix))
        return "\n".join(lines)

    def _provider_detail_markup(self, provider_name: str, language: str) -> Dict[str, object]:
        provider = next((item for item in self.agent.list_providers() if item.name == provider_name), None)
        if not provider:
            return {"inline_keyboard": [[{"text": "Назад" if language == "ru" else "Back", "callback_data": "pm:list"}]]}
        rows: List[List[Dict[str, str]]] = []
        toggle_text = "Выключить" if getattr(provider, "enabled", True) else "Включить"
        if language != "ru":
            toggle_text = "Disable" if getattr(provider, "enabled", True) else "Enable"
        rows.append(
            [
                {"text": toggle_text, "callback_data": "pm:toggle:{0}".format(provider.name)},
                {"text": "Удалить провайдера" if language == "ru" else "Delete provider", "callback_data": "pm:delprov:{0}".format(provider.name)},
            ]
        )
        for index, model in enumerate(provider.models):
            rows.append(
                [
                    {"text": "Primary {0}".format(index + 1), "callback_data": "pm:setp:{0}:{1}".format(provider.name, index)},
                    {"text": "Simple {0}".format(index + 1), "callback_data": "pm:sets:{0}:{1}".format(provider.name, index)},
                ]
            )
            rows.append(
                [
                    {"text": "Удалить модель {0}".format(index + 1) if language == "ru" else "Delete model {0}".format(index + 1), "callback_data": "pm:delmod:{0}:{1}".format(provider.name, index)},
                ]
            )
        rows.append(
            [
                {"text": "Назад" if language == "ru" else "Back", "callback_data": "pm:list"},
            ]
        )
        return {"inline_keyboard": rows}

    def _handle_provider_menu_callback(self, chat_id: int, message_id: int, data: str, language: str) -> tuple[bool, str]:
        if data == "pm:list":
            self.client.edit_message_text(
                chat_id,
                message_id,
                self._format_provider_inventory(language),
                reply_markup=self._provider_list_markup(language),
            )
            return True, "Готово" if language == "ru" else "Done"
        if data.startswith("pm:show:"):
            provider_name = data.split(":", 2)[2].strip()
            self.client.edit_message_text(
                chat_id,
                message_id,
                self._provider_detail_text(provider_name, language),
                reply_markup=self._provider_detail_markup(provider_name, language),
            )
            return True, provider_name
        if data.startswith("pm:toggle:"):
            provider_name = data.split(":", 2)[2].strip()
            provider = next((item for item in self.agent.list_providers() if item.name == provider_name), None)
            if not provider:
                return False, "Missing provider"
            self.agent.set_provider_enabled(provider_name, not getattr(provider, "enabled", True))
            self.client.edit_message_text(
                chat_id,
                message_id,
                self._provider_detail_text(provider_name, language),
                reply_markup=self._provider_detail_markup(provider_name, language),
            )
            return True, "OK"
        if data.startswith("pm:delprov:"):
            provider_name = data.split(":", 2)[2].strip()
            self.agent.remove_provider(provider_name)
            self.client.edit_message_text(
                chat_id,
                message_id,
                self._format_provider_inventory(language),
                reply_markup=self._provider_list_markup(language),
            )
            return True, "Deleted"
        if data.startswith("pm:setp:") or data.startswith("pm:sets:") or data.startswith("pm:delmod:"):
            parts = data.split(":")
            if len(parts) != 4:
                return False, "Bad callback"
            action, provider_name, model_index_raw = parts[1], parts[2], parts[3]
            provider = next((item for item in self.agent.list_providers() if item.name == provider_name), None)
            if not provider:
                return False, "Missing provider"
            try:
                model_index = int(model_index_raw)
            except ValueError:
                return False, "Bad model index"
            if model_index < 0 or model_index >= len(provider.models):
                return False, "Bad model index"
            model_name = provider.models[model_index].name
            if action == "setp":
                self.agent.set_primary_model(provider_name, model_name)
            elif action == "sets":
                self.agent.set_simple_task_model(provider_name, model_name)
            else:
                self.agent.remove_provider_model(provider_name, model_name)
            next_provider = next((item for item in self.agent.list_providers() if item.name == provider_name), None)
            if next_provider:
                self.client.edit_message_text(
                    chat_id,
                    message_id,
                    self._provider_detail_text(provider_name, language),
                    reply_markup=self._provider_detail_markup(provider_name, language),
                )
            else:
                self.client.edit_message_text(
                    chat_id,
                    message_id,
                    self._format_provider_inventory(language),
                    reply_markup=self._provider_list_markup(language),
                )
            return True, "OK"
        return False, "Unsupported action"

    def _handle_memory_menu_callback(self, chat_id: int, message_id: int, data: str, language: str) -> tuple[bool, str]:
        session_id = self._latest_session_id_for_chat(chat_id)
        if data == "mm:show":
            suggestions = self.agent.review_memory_policy(session_id=session_id)
            self.client.edit_message_text(
                chat_id,
                message_id,
                self._memory_menu_text(chat_id, language, suggestions=suggestions),
                reply_markup=self._memory_menu_markup(language),
            )
            return True, "OK"
        if data == "mm:review":
            suggestions = self.agent.review_memory_policy(session_id=session_id)
            notice = (
                "переносов нет" if language == "ru" and not suggestions else
                "{0} переносов".format(len(suggestions)) if language == "ru" else
                "no moves" if not suggestions else
                "{0} moves".format(len(suggestions))
            )
            self.client.edit_message_text(
                chat_id,
                message_id,
                self._memory_menu_text(chat_id, language, suggestions=suggestions),
                reply_markup=self._memory_menu_markup(language),
            )
            return True, notice
        if data == "mm:apply":
            applied = self.agent.apply_memory_policy(session_id=session_id, archive_limit=3)
            banner = (
                "; ".join(applied[:2])
                if applied
                else ("авто-переносов нет" if language == "ru" else "no automatic moves")
            )
            suggestions = self.agent.review_memory_policy(session_id=session_id)
            self.client.edit_message_text(
                chat_id,
                message_id,
                self._memory_menu_text(chat_id, language, suggestions=suggestions, banner=banner),
                reply_markup=self._memory_menu_markup(language),
            )
            return True, "OK"
        if data == "mm:flush":
            if not session_id:
                banner = "нет сессии для переноса" if language == "ru" else "no session to flush"
            else:
                promoted, used_summary, flushed = self.agent.flush_session(session_id, outcome_summary="")
                banner = (
                    "short -> long, записей: {0}, итог: {1}".format(promoted, used_summary)
                    if flushed and language == "ru"
                    else "short -> long, records: {0}, summary: {1}".format(promoted, used_summary)
                    if flushed
                    else "короткая память уже пуста" if language == "ru" else "short-term memory is already empty"
                )
            suggestions = self.agent.review_memory_policy(session_id=session_id)
            self.client.edit_message_text(
                chat_id,
                message_id,
                self._memory_menu_text(chat_id, language, suggestions=suggestions, banner=banner),
                reply_markup=self._memory_menu_markup(language),
            )
            return True, "OK"
        return False, "Unsupported action"

    def _latest_session_id_for_chat(self, chat_id: int) -> Optional[str]:
        job = self.agent.latest_job(source="telegram", chat_id=chat_id)
        session_id = getattr(job, "session_id", "") if job else ""
        return str(session_id).strip() or None

    def _handle_control_directive(self, chat_id: int, message_id: int, text: str, language: str) -> bool:
        command, argument = self._resolve_control_directive(text)
        if not command:
            return False
        self.client.send_chat_action(chat_id, action="typing")
        if command == "/doctor":
            doctor = RuntimeDoctor(self.agent.config, self.agent.store, self.agent.provider_registry)
            report = doctor.inspect()
            self.client.send_message(chat_id, self._format_doctor(report, language), reply_to_message_id=message_id)
            return True
        if command == "/first_run":
            doctor = RuntimeDoctor(self.agent.config, self.agent.store, self.agent.provider_registry)
            report = doctor.inspect()
            rendered = format_first_run(report, language=language)
            self.client.send_message(chat_id, rendered, reply_to_message_id=message_id)
            return True
        if command == "/provider_doctor":
            rendered = format_provider_doctor(
                self.agent.config,
                self.agent.list_providers(),
                language=language,
                overrides=self.agent.list_task_model_overrides(),
            )
            self.client.send_message(chat_id, rendered, reply_to_message_id=message_id)
            return True
        if command == "/jobs":
            jobs = self.agent.list_jobs(source="telegram", chat_id=chat_id, limit=6)
            self.client.send_message(chat_id, self._format_jobs(jobs, language), reply_to_message_id=message_id)
            return True
        job = self.agent.find_job(argument, source="telegram", chat_id=chat_id) if argument else self.agent.latest_job(source="telegram", chat_id=chat_id)
        if not job:
            reply = (
                "Не вижу подходящую задачу для этого чата."
                if argument and language == "ru"
                else "Активных задач пока нет."
                if language == "ru"
                else "I could not find a matching job for this chat."
                if argument
                else "There are no tracked jobs yet."
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True
        if command == "/pause":
            job = self.agent.pause_job(job.id) or job
            reply = (
                "Пауза поставлена. Если сейчас идёт shell-команда, Ari попробует остановить её. Если это невозможно, пауза всё равно сработает на ближайшей безопасной границе."
                if language == "ru"
                else "Pause requested. If a shell command is currently running, Ari will try to interrupt it. If that is not possible, the pause will still apply at the next safe boundary."
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True
        if command == "/resume":
            job = self.agent.resume_job(job.id) or job
            reply = "Задача снова в очереди." if language == "ru" else "The job is queued again."
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True
        if command == "/stop":
            job = self.agent.stop_job(job.id) or job
            reply = (
                "Остановка поставлена. Если сейчас идёт shell-команда, Ari попробует прервать её. Если это невозможно, остановка всё равно сработает на ближайшей безопасной границе."
                if language == "ru"
                else "Stop requested. If a shell command is currently running, Ari will try to interrupt it. If that is not possible, the job will still stop at the next safe boundary."
            )
            self.client.send_message(chat_id, reply, reply_to_message_id=message_id)
            return True
        snapshot = self.agent.job_status_snapshot(job)
        if command == "/why":
            self.client.send_message(chat_id, self._format_why(snapshot, language), reply_to_message_id=message_id)
            return True
        if command == "/trace":
            events = self.agent.recent_task_events(job.task, limit=6)
            self.client.send_message(chat_id, self._format_trace(job, events, language), reply_to_message_id=message_id)
            return True
        self.client.send_message(chat_id, self._format_status(snapshot, language), reply_to_message_id=message_id)
        return True

    def _resolve_control_directive(self, text: str) -> tuple[str, str]:
        direct_map = (
            (self.STATUS_PATTERNS | {"/status"}, "/status"),
            (self.WHY_PATTERNS | {"/why"}, "/why"),
            (self.TRACE_PATTERNS | {"/trace"}, "/trace"),
            (self.JOBS_PATTERNS | {"/jobs"}, "/jobs"),
            (self.FIRST_RUN_PATTERNS | {"/first_run"}, "/first_run"),
            (self.PROVIDER_PATTERNS | {"/provider_doctor"}, "/provider_doctor"),
            (self.PAUSE_PATTERNS, "/pause"),
            (self.RESUME_PATTERNS, "/resume"),
            (self.STOP_PATTERNS, "/stop"),
            (self.DOCTOR_PATTERNS, "/doctor"),
        )
        for patterns, canonical in direct_map:
            argument = self._match_alias_argument(text, patterns)
            if argument is not None:
                return canonical, argument
        return "", ""

    def _direct_reply(self, text: str, language: str, chat_id: int = 0) -> Optional[str]:
        normalized = self._lookup_text(text)
        if normalized in self.GREETING_PATTERNS:
            if language == "ru":
                return "Привет. Я на связи. Можешь дать задачу, попросить что-то запомнить или прислать материал для индексации."
            return "Hello. I'm here. You can give me a task, ask me to remember something, or send material to index."
        if normalized in self.STATUS_PATTERNS:
            job = self.agent.latest_job(source="telegram", chat_id=chat_id)
            if not job:
                return "Активных задач пока нет." if language == "ru" else "There are no tracked jobs right now."
            snapshot = self.agent.job_status_snapshot(job)
            return self._format_status(snapshot, language)
        if normalized in self.WHY_PATTERNS:
            job = self.agent.latest_job(source="telegram", chat_id=chat_id)
            if not job:
                return "Активных задач пока нет." if language == "ru" else "There are no tracked jobs right now."
            snapshot = self.agent.job_status_snapshot(job)
            return self._format_why(snapshot, language)
        if normalized in self.TRACE_PATTERNS:
            job = self.agent.latest_job(source="telegram", chat_id=chat_id)
            if not job:
                return "Активных задач пока нет." if language == "ru" else "There are no tracked jobs right now."
            events = self.agent.recent_task_events(job.task, limit=6)
            return self._format_trace(job, events, language)
        if normalized in self.JOBS_PATTERNS:
            jobs = self.agent.list_jobs(source="telegram", chat_id=chat_id, limit=6)
            return self._format_jobs(jobs, language)
        if normalized in self.FIRST_RUN_PATTERNS:
            doctor = RuntimeDoctor(self.agent.config, self.agent.store, self.agent.provider_registry)
            report = doctor.inspect()
            return format_first_run(report, language=language)
        if normalized in self.PROVIDER_PATTERNS:
            return format_provider_doctor(
                self.agent.config,
                self.agent.list_providers(),
                language=language,
                overrides=self.agent.list_task_model_overrides(),
            )
        if normalized in self.HELP_PATTERNS:
            if language == "ru":
                return (
                    "Я могу вести задачу, сохранять знания в память и принимать команды вроде "
                    "`запомни факт: ключ: значение`, `запомни это: ...`, `запомни урок: ...`, `очисти короткую память: ...`, "
                    "`/doctor`, `/first_run`, `/provider_doctor`, `/provider_bootstrap ...`, `/provider_simple ...`, `/trace`, `/jobs`."
                )
            return (
                "I can work on tasks, store knowledge in memory, and accept commands like "
                "`remember fact: key: value`, `remember this: ...`, `remember lesson: ...`, `flush memory: ...`, "
                "`/doctor`, `/first_run`, `/provider_doctor`, `/provider_bootstrap ...`, `/provider_simple ...`, `/trace`, `/jobs`."
            )
        return None

    @staticmethod
    def _extract_memory_flush(text: str) -> Optional[str]:
        stripped = TelegramAgentService._compact_text(text)
        lowered = stripped.lower().rstrip("!?.,:;")
        exact_markers = {
            "/memory_flush": "",
            "memory flush": "",
            "flush memory": "",
            "очисти короткую память": "",
            "сохрани сессию": "",
            "закрой сессию": "",
        }
        if lowered in exact_markers:
            return exact_markers[lowered]
        prefixes = (
            "/memory_flush ",
            "memory flush:",
            "flush memory:",
            "очисти короткую память:",
            "сохрани сессию:",
            "закрой сессию:",
        )
        for prefix in prefixes:
            if lowered.startswith(prefix):
                return stripped[len(prefix) :].strip()
        return None

    def _should_show_progress(self, text: str) -> bool:
        normalized = self._lookup_text(text)
        if not normalized:
            return False
        if normalized in self.GREETING_PATTERNS or normalized in self.HELP_PATTERNS:
            return False
        if len(normalized) > 80:
            return True
        return any(marker in normalized for marker in self.WORKFLOW_MARKERS)

    @staticmethod
    def _queued_text(summary: str, language: str = "ru") -> str:
        if language == "ru":
            return "Задачу поставил в очередь и начал фоновую работу.\nКратко: {0}".format(summary.strip() or "без краткого описания")
        return "The task is queued and background work has started.\nSummary: {0}".format(summary.strip() or "no summary")

    def send_digest(self, chat_id: int, text: str, title: str = "", language: str = "ru") -> Dict[str, object]:
        clean_text = " ".join(text.strip().split())
        if not clean_text:
            raise ValueError("Digest text must not be empty.")
        if title.strip():
            prefix = "Важное" if language == "ru" else "Important"
            message = "{0}: {1}\n\n{2}".format(prefix, title.strip(), clean_text)
        else:
            prefix = "Важная заметка" if language == "ru" else "Important note"
            message = "{0}\n\n{1}".format(prefix, clean_text)
        return self.client.send_message(chat_id, message, disable_notification=True)

    def send_file(self, chat_id: int, file_path: Path, caption: str = "") -> Dict[str, object]:
        return self.client.send_document(chat_id, file_path=file_path, caption=caption, disable_notification=True)

    @staticmethod
    def _parse_lesson_body(body: str) -> Optional[Dict[str, object]]:
        lines = [line.strip() for line in body.splitlines() if line.strip()]
        if not lines:
            return None
        topic = lines[0]
        do_steps: List[str] = []
        avoid_steps: List[str] = []
        summary = ""
        current = ""
        for line in lines[1:]:
            lowered = line.lower()
            if lowered.startswith("summary:") or lowered.startswith("итог:"):
                summary = line.split(":", 1)[1].strip() if ":" in line else line
                current = ""
                continue
            if lowered.startswith("do:") or lowered.startswith("правильно:"):
                current = "do"
                payload = line.split(":", 1)[1].strip() if ":" in line else ""
                if payload:
                    do_steps.append(payload)
                continue
            if lowered.startswith("avoid:") or lowered.startswith("не делать:"):
                current = "avoid"
                payload = line.split(":", 1)[1].strip() if ":" in line else ""
                if payload:
                    avoid_steps.append(payload)
                continue
            if line.startswith("- "):
                if current == "do":
                    do_steps.append(line[2:].strip())
                elif current == "avoid":
                    avoid_steps.append(line[2:].strip())
                continue
        if not do_steps and not avoid_steps:
            return None
        return {
            "topic": topic,
            "summary": summary or "Procedural lesson for {0}".format(topic),
            "do_steps": do_steps,
            "avoid_steps": avoid_steps,
        }

    @staticmethod
    def _format_answer(report: RunReport, language: str = "ru") -> str:
        verified = [event for event in report.events if event.status == "verified"]
        failed = [event for event in report.events if event.status == "failed"]
        planned = [step.title for step in report.plan.steps]
        if report.final_status == "need_user":
            if language == "ru":
                lines = [
                    "Остановился и возвращаю задачу тебе.",
                    "Причина: {0}".format(report.need_user_reason or "агент исчерпал лимит попыток"),
                    "Попыток: {0}".format(report.attempt_count),
                ]
                if report.need_user_step_title:
                    lines.append("Проблемный этап: {0}".format(report.need_user_step_title))
                if report.blocker_info:
                    lines.append("Нужно: {0}".format(report.blocker_info.missing))
                    lines.append("Что прислать/сделать: {0}".format(report.blocker_info.what_to_send))
                return "\n".join(lines)
            lines = [
                "I stopped and returned the task to you.",
                "Reason: {0}".format(report.need_user_reason or "the agent exhausted its retry budget"),
                "Attempts: {0}".format(report.attempt_count),
            ]
            if report.need_user_step_title:
                lines.append("Blocked step: {0}".format(report.need_user_step_title))
            if report.blocker_info:
                lines.append("Need: {0}".format(report.blocker_info.missing))
                lines.append("What to send/do: {0}".format(report.blocker_info.what_to_send))
            return "\n".join(lines)
        if report.final_status == "paused":
            return "Задача поставлена на паузу." if language == "ru" else "The job is paused."
        if report.final_status == "stopped":
            return "Задача остановлена." if language == "ru" else "The job was stopped."

        if language == "ru":
            if verified:
                lines = ["Готово."]
                lines.extend("- {0}".format(event.observation[:220]) for event in verified[:3])
                if failed:
                    lines.append("Есть шаги, которые ещё требуют внимания: {0}.".format(len(failed)))
                if report.retry_count:
                    lines.append("Автоповторы: {0}.".format(report.retry_count))
                if report.rethink_count:
                    lines.append("Переосмыслений: {0}.".format(report.rethink_count))
                return "\n".join(lines)

            lines = ["Задачу принял."]
            if planned:
                lines.append("План: {0}.".format(", ".join(planned[:3])))
            if failed and not verified:
                lines.append("Есть шаги с ошибками: {0}.".format(len(failed)))
            return "\n".join(lines)

        if verified:
            lines = ["Done."]
            lines.extend("- {0}".format(event.observation[:220]) for event in verified[:3])
            if failed:
                lines.append("Some steps still need attention: {0}.".format(len(failed)))
            if report.retry_count:
                lines.append("Auto-retries: {0}.".format(report.retry_count))
            if report.rethink_count:
                lines.append("Rethinks: {0}.".format(report.rethink_count))
            return "\n".join(lines)

        lines = ["Task received."]
        if planned:
            lines.append("Plan: {0}.".format(", ".join(planned[:3])))
        return "\n".join(lines)

    @staticmethod
    def _blocked_text(language: str, detail: str) -> str:
        if language == "ru":
            return "Нужно вмешательство пользователя.\n{0}".format(detail)
        return "User action is required.\n{0}".format(detail)

    @staticmethod
    def _format_status(snapshot: dict, language: str) -> str:
        step = snapshot.get("current_step_title") or "-"
        liveness = str(snapshot.get("liveness", "idle") or "idle")
        heartbeat_age = snapshot.get("heartbeat_age_sec")
        stale_after = snapshot.get("stale_after_sec")
        next_retry_in = snapshot.get("next_retry_in_sec")
        progress_phase = str(snapshot.get("progress_phase", "") or "")
        progress_detail = str(snapshot.get("progress_detail", "") or "")
        progress_label = ""
        if progress_phase:
            phase_style = PHASE_STYLES.get(progress_phase, PHASE_STYLES.get("working", {}))
            progress_label = str(phase_style.get(language, phase_style.get("en", progress_phase)) or progress_phase)
        if language == "ru":
            liveness_label = {
                "alive": "живой процесс",
                "stale": "похоже зависло или умерло",
                "cooldown": "ждёт повторной попытки",
                "idle": "не активна",
            }.get(liveness, liveness)
            activity = "Активность: {0}".format(liveness_label)
            if heartbeat_age is not None:
                activity += ", heartbeat {0} сек назад".format(heartbeat_age)
            if stale_after and liveness in {"alive", "stale"}:
                activity += ", stale after {0} сек".format(stale_after)
            if next_retry_in and liveness == "cooldown":
                activity += ", до следующей попытки {0} сек".format(next_retry_in)
        else:
            liveness_label = {
                "alive": "process is alive",
                "stale": "looks stalled or dead",
                "cooldown": "waiting before retry",
                "idle": "not active",
            }.get(liveness, liveness)
            activity = "Activity: {0}".format(liveness_label)
            if heartbeat_age is not None:
                activity += ", heartbeat {0} sec ago".format(heartbeat_age)
            if stale_after and liveness in {"alive", "stale"}:
                activity += ", stale after {0} sec".format(stale_after)
            if next_retry_in and liveness == "cooldown":
                activity += ", next retry in {0} sec".format(next_retry_in)
        if language == "ru":
            lines = [
                "Статус задачи: {0}".format(snapshot.get("status", "-")),
                "Задача: {0}".format(snapshot.get("summary", snapshot.get("task", ""))),
                "Текущий этап: {0}".format(step),
                "Фаза: {0}".format(progress_label or "-"),
                activity,
                "Попытки: {0}, ретраи: {1}, переосмысления: {2}".format(
                    snapshot.get("attempt_count", 0),
                    snapshot.get("retry_count", 0),
                    snapshot.get("rethink_count", 0),
                ),
            ]
            if progress_detail:
                lines.append("Деталь: {0}".format(progress_detail))
            if snapshot.get("need_user_reason"):
                lines.append("Причина блокировки: {0}".format(snapshot["need_user_reason"]))
            return "\n".join(lines)
        lines = [
            "Job status: {0}".format(snapshot.get("status", "-")),
            "Task: {0}".format(snapshot.get("summary", snapshot.get("task", ""))),
            "Current step: {0}".format(step),
            "Phase: {0}".format(progress_label or "-"),
            activity,
            "Attempts: {0}, retries: {1}, rethinks: {2}".format(
                snapshot.get("attempt_count", 0),
                snapshot.get("retry_count", 0),
                snapshot.get("rethink_count", 0),
            ),
        ]
        if progress_detail:
            lines.append("Detail: {0}".format(progress_detail))
        if snapshot.get("need_user_reason"):
            lines.append("Block reason: {0}".format(snapshot["need_user_reason"]))
        return "\n".join(lines)

    @staticmethod
    def _format_why(snapshot: dict, language: str) -> str:
        blocker = snapshot.get("blocker")
        if language == "ru":
            if blocker:
                return "\n".join(
                    [
                        "Почему задача остановилась:",
                        "Категория: {0}".format(blocker.category),
                        "Что не хватает: {0}".format(blocker.missing),
                        "Зачем это нужно: {0}".format(blocker.why_needed),
                        "Проблемный этап: {0}".format(blocker.blocked_step or snapshot.get("current_step_title") or "-"),
                        "Что прислать/сделать: {0}".format(blocker.what_to_send),
                        "Что будет дальше: {0}".format(blocker.resume_hint),
                    ]
                )
            return "Подробной причины блокировки пока нет." if snapshot.get("status") == "need_user" else "Сейчас задача не заблокирована."
        if blocker:
            return "\n".join(
                [
                    "Why the job stopped:",
                    "Category: {0}".format(blocker.category),
                    "Missing: {0}".format(blocker.missing),
                    "Why needed: {0}".format(blocker.why_needed),
                    "Blocked step: {0}".format(blocker.blocked_step or snapshot.get("current_step_title") or "-"),
                    "What to send/do: {0}".format(blocker.what_to_send),
                    "What happens next: {0}".format(blocker.resume_hint),
                ]
            )
        return "No detailed blocker is stored yet." if snapshot.get("status") == "need_user" else "The job is not blocked right now."

    @staticmethod
    def _format_doctor(report, language: str) -> str:
        summary = str(getattr(report, "summary", "ok"))
        checks = list(getattr(report, "checks", []))
        actions = list(getattr(report, "actions", []))
        top_warnings = [item for item in checks if getattr(item, "level", "") in {"warn", "error"}][:4]
        if language == "ru":
            lines = [
                "Состояние Ari: {0}".format(summary),
                "Jobs: active={0}, queued={1}, blocked={2}, paused={3}, done={4}".format(
                    getattr(report, "active_jobs", 0),
                    getattr(report, "queued_jobs", 0),
                    getattr(report, "blocked_jobs", 0),
                    getattr(report, "paused_jobs", 0),
                    getattr(report, "done_jobs", 0),
                ),
                "Providers: {0}".format(getattr(report, "provider_count", 0)),
            ]
            if top_warnings:
                lines.append("Главные замечания:")
                lines.extend(
                    "- {0}: {1}".format(getattr(item, "label", "?"), getattr(item, "detail", ""))
                    for item in top_warnings
                )
            if actions:
                lines.append("Что сделать сейчас:")
                lines.extend(
                    "- {0}{1}".format(
                        getattr(item, "detail", ""),
                        "\n  cmd: {0}".format(getattr(item, "command", "")) if getattr(item, "command", "") else "",
                    )
                    for item in actions[:3]
                )
            return "\n".join(lines)
        lines = [
            "Ari status: {0}".format(summary),
            "Jobs: active={0}, queued={1}, blocked={2}, paused={3}, done={4}".format(
                getattr(report, "active_jobs", 0),
                getattr(report, "queued_jobs", 0),
                getattr(report, "blocked_jobs", 0),
                getattr(report, "paused_jobs", 0),
                getattr(report, "done_jobs", 0),
            ),
            "Providers: {0}".format(getattr(report, "provider_count", 0)),
        ]
        if top_warnings:
            lines.append("Main warnings:")
            lines.extend(
                "- {0}: {1}".format(getattr(item, "label", "?"), getattr(item, "detail", ""))
                for item in top_warnings
            )
        if actions:
            lines.append("Do this next:")
            lines.extend(
                "- {0}{1}".format(
                    getattr(item, "detail", ""),
                    "\n  cmd: {0}".format(getattr(item, "command", "")) if getattr(item, "command", "") else "",
                )
                for item in actions[:3]
            )
        return "\n".join(lines)

    @staticmethod
    def _format_trace(job, events, language: str) -> str:
        if language == "ru":
            lines = [
                "Последние события задачи:",
                "Задача: {0}".format(getattr(job, "summary", getattr(job, "task", ""))),
            ]
            if not events:
                lines.append("Пока нет сохранённых execution events.")
                return "\n".join(lines)
            lines.extend(
                "- [{0}] {1}: {2}".format(
                    getattr(event, "status", "?"),
                    getattr(event, "step_id", "-"),
                    " ".join(str(getattr(event, "observation", "")).split())[:180],
                )
                for event in events
            )
            return "\n".join(lines)
        lines = [
            "Recent task events:",
            "Task: {0}".format(getattr(job, "summary", getattr(job, "task", ""))),
        ]
        if not events:
            lines.append("No execution events are stored yet.")
            return "\n".join(lines)
        lines.extend(
            "- [{0}] {1}: {2}".format(
                getattr(event, "status", "?"),
                getattr(event, "step_id", "-"),
                " ".join(str(getattr(event, "observation", "")).split())[:180],
            )
            for event in events
        )
        return "\n".join(lines)

    def _format_jobs(self, jobs, language: str) -> str:
        if language == "ru":
            if not jobs:
                return "Задач этого чата пока нет."
            lines = ["Последние задачи:"]
            for job in jobs:
                snapshot = self.agent.job_status_snapshot(job)
                phase = snapshot.get("progress_phase") or "-"
                step = snapshot.get("current_step_title") or "-"
                lines.append(
                    "- {0} | {1} | phase={2} | step={3} | attempts={4}".format(
                        str(getattr(job, "status", "-")),
                        str(getattr(job, "summary", getattr(job, "task", "")))[:70],
                        phase,
                        step[:40],
                        snapshot.get("attempt_count", 0),
                    )
                )
            return "\n".join(lines)
        if not jobs:
            return "There are no tracked jobs for this chat yet."
        lines = ["Recent jobs:"]
        for job in jobs:
            snapshot = self.agent.job_status_snapshot(job)
            phase = snapshot.get("progress_phase") or "-"
            step = snapshot.get("current_step_title") or "-"
            lines.append(
                "- {0} | {1} | phase={2} | step={3} | attempts={4}".format(
                    str(getattr(job, "status", "-")),
                    str(getattr(job, "summary", getattr(job, "task", "")))[:70],
                    phase,
                    step[:40],
                    snapshot.get("attempt_count", 0),
                )
            )
        return "\n".join(lines)

    @staticmethod
    def _limit_text(text: str, limit: int = 120) -> str:
        clean = " ".join(str(text).strip().split())
        if len(clean) <= limit:
            return clean
        return clean[: max(0, limit - 3)] + "..."
