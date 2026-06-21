from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional
from urllib import error, request

from .provider_routing import ProviderProfile


@dataclass
class ChatMessage:
    role: str
    content: str


@dataclass
class LLMProviderError(Exception):
    message: str
    status_code: int = 0
    error_code: str = ""
    retry_after_sec: float = 0.0

    def __str__(self) -> str:
        return self.message


@dataclass
class HTTPRequest:
    method: str
    url: str
    headers: Dict[str, str]
    body: bytes


@dataclass
class HTTPResponse:
    status_code: int
    headers: Dict[str, str]
    body: bytes


class ProviderLLMClient:
    def __init__(self, timeout_sec: int = 45, transport: Optional[Callable[[HTTPRequest], HTTPResponse]] = None) -> None:
        self.timeout_sec = timeout_sec
        self.transport = transport or self._default_transport

    def create_plan_payload(self, provider: ProviderProfile, model_name: str, task: str) -> Dict[str, object]:
        messages = self._plan_messages(task)
        if provider.kind.lower() == "ollama":
            response_payload = self._request_ollama(provider, model_name, messages)
            content = str(((response_payload.get("message") or {}) if isinstance(response_payload, dict) else {}).get("content", ""))
            if not content:
                raise LLMProviderError("Ollama returned an empty plan response.")
            return self._parse_json_content(content)

        response_payload = self._request_openai_compatible(provider, model_name, messages)
        content = self._extract_openai_content(response_payload)
        if not content:
            raise LLMProviderError("Provider returned an empty plan response.")
        return self._parse_json_content(content)

    @staticmethod
    def _plan_messages(task: str) -> List[ChatMessage]:
        system = (
            "You are a terse Linux task planner for an autonomous coding agent. "
            "Think in English. Return JSON only with keys summary and steps. "
            "steps must be an array of 1 to 5 objects with keys title, objective, command, verification_hint. "
            "Keep titles short. Keep summary under 140 characters. "
            "Prefer concrete shell commands only when clearly useful, otherwise set command to an empty string."
        )
        user = "Task:\n{0}".format(task.strip())
        return [ChatMessage(role="system", content=system), ChatMessage(role="user", content=user)]

    def _request_openai_compatible(
        self,
        provider: ProviderProfile,
        model_name: str,
        messages: List[ChatMessage],
    ) -> Dict[str, object]:
        api_base = provider.api_base.strip() or "https://api.openai.com/v1"
        url = self._append_path(api_base, "/chat/completions")
        headers = {"Content-Type": "application/json"}
        if provider.api_key_env:
            api_key = os.getenv(provider.api_key_env, "").strip()
            if not api_key:
                raise LLMProviderError("Missing API key in environment variable {0}".format(provider.api_key_env))
            headers["Authorization"] = "Bearer {0}".format(api_key)
        payload = {
            "model": model_name,
            "messages": [{"role": item.role, "content": item.content} for item in messages],
            "temperature": 0.2,
            "max_tokens": 500,
        }
        return self._send_json(provider, HTTPRequest("POST", url, headers, json.dumps(payload).encode("utf-8")))

    def _request_ollama(
        self,
        provider: ProviderProfile,
        model_name: str,
        messages: List[ChatMessage],
    ) -> Dict[str, object]:
        api_base = provider.api_base.strip() or "http://127.0.0.1:11434"
        url = self._append_path(api_base, "/api/chat")
        payload = {
            "model": model_name,
            "messages": [{"role": item.role, "content": item.content} for item in messages],
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.2, "num_predict": 500},
        }
        headers = {"Content-Type": "application/json"}
        return self._send_json(provider, HTTPRequest("POST", url, headers, json.dumps(payload).encode("utf-8")))

    def _send_json(self, provider: ProviderProfile, http_request: HTTPRequest) -> Dict[str, object]:
        try:
            response = self.transport(http_request)
        except LLMProviderError:
            raise
        except error.HTTPError as exc:
            body = exc.read() if hasattr(exc, "read") else b""
            headers = {str(key).lower(): str(value) for key, value in dict(exc.headers or {}).items()}
            raise self._build_provider_error(provider, exc.code, headers, body)
        except error.URLError as exc:
            raise LLMProviderError("Provider request failed: {0}".format(exc.reason))

        text = response.body.decode("utf-8", errors="replace").strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise LLMProviderError("Provider returned invalid JSON: {0}".format(exc))
        if not isinstance(parsed, dict):
            raise LLMProviderError("Provider returned an unexpected JSON shape.")
        return parsed

    def _default_transport(self, http_request: HTTPRequest) -> HTTPResponse:
        req = request.Request(
            url=http_request.url,
            data=http_request.body,
            headers=http_request.headers,
            method=http_request.method,
        )
        with request.urlopen(req, timeout=self.timeout_sec) as response:
            headers = {str(key).lower(): str(value) for key, value in response.headers.items()}
            return HTTPResponse(
                status_code=int(getattr(response, "status", response.getcode())),
                headers=headers,
                body=response.read(),
            )

    @staticmethod
    def _append_path(base: str, suffix: str) -> str:
        normalized = base.rstrip("/")
        if normalized.endswith(suffix):
            return normalized
        return normalized + suffix

    @staticmethod
    def _extract_openai_content(payload: Dict[str, object]) -> str:
        choices = payload.get("choices", [])
        if not isinstance(choices, list) or not choices:
            return ""
        first = choices[0]
        if not isinstance(first, dict):
            return ""
        message = first.get("message", {})
        if not isinstance(message, dict):
            return ""
        return str(message.get("content", "") or "")

    @staticmethod
    def _parse_json_content(content: str) -> Dict[str, object]:
        cleaned = content.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`")
            if cleaned.startswith("json"):
                cleaned = cleaned[4:].strip()
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise LLMProviderError("Model response was not valid JSON: {0}".format(exc))
        if not isinstance(parsed, dict):
            raise LLMProviderError("Model response must be a JSON object.")
        return parsed

    def _build_provider_error(
        self,
        provider: ProviderProfile,
        status_code: int,
        headers: Dict[str, str],
        body: bytes,
    ) -> LLMProviderError:
        text = body.decode("utf-8", errors="replace").strip()
        message = text or "Provider request failed."
        error_code = ""
        try:
            payload = json.loads(text) if text else {}
        except json.JSONDecodeError:
            payload = {}
        if isinstance(payload, dict):
            error_payload = payload.get("error", payload)
            if isinstance(error_payload, dict):
                message = str(error_payload.get("message", message) or message)
                error_code = str(error_payload.get("code", "") or "")
            elif isinstance(error_payload, str) and error_payload:
                message = error_payload
        retry_after_raw = headers.get("retry-after", "")
        retry_after_sec = 0.0
        if retry_after_raw:
            try:
                retry_after_sec = float(retry_after_raw)
            except ValueError:
                retry_after_sec = 0.0
        prefix = provider.kind.upper()
        return LLMProviderError(
            message="{0} provider error: {1}".format(prefix, message),
            status_code=status_code,
            error_code=error_code,
            retry_after_sec=retry_after_sec,
        )
