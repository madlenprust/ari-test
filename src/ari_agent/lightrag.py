from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional
from urllib import error, request


LIGHTRAG_QUERY_MODES = {"naive", "local", "global", "hybrid", "mix"}


@dataclass
class LightRAGProfile:
    """Knowledge-layer settings for either local fallback or a live LightRAG server."""

    default_mode: str = "mix"
    backend: str = "local"
    api_base: str = ""
    api_key: str = ""
    timeout_sec: int = 30

    def normalize_mode(self, mode: Optional[str] = None) -> str:
        candidate = (mode or self.default_mode or "mix").lower()
        if candidate not in LIGHTRAG_QUERY_MODES:
            return "mix"
        return candidate

    def backend_name(self) -> str:
        candidate = (self.backend or "local").strip().lower()
        if candidate not in {"local", "lightrag"}:
            return "local"
        return candidate

    def uses_remote(self) -> bool:
        return self.backend_name() == "lightrag" and bool(self.api_base.strip())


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


@dataclass
class LightRAGSearchResult:
    title: str
    text: str
    source: str = ""
    document_id: str = ""
    metadata: Dict[str, object] = field(default_factory=dict)
    score: float = 0.0


@dataclass
class LightRAGError(Exception):
    message: str
    status_code: int = 0

    def __str__(self) -> str:
        return self.message


class LightRAGClient:
    def __init__(self, profile: LightRAGProfile, transport: Optional[Callable[[HTTPRequest], HTTPResponse]] = None) -> None:
        self.profile = profile
        self.transport = transport or self._default_transport

    def ingest_text(
        self,
        title: str,
        text: str,
        source: str = "",
        metadata: Optional[Dict[str, object]] = None,
    ) -> str:
        url = self._append_path(self.profile.api_base, "/documents/text")
        payload = {
            "text": text,
            "description": title.strip(),
        }
        if metadata:
            payload["metadata"] = {**metadata, "title": title.strip(), "source": source.strip()}
        elif source:
            payload["metadata"] = {"title": title.strip(), "source": source.strip()}
        response = self._send_json("POST", url, payload)
        return self._extract_track_id(response)

    def query(self, query: str, mode: str = "mix", limit: int = 5) -> List[LightRAGSearchResult]:
        url = self._append_path(self.profile.api_base, "/query")
        payload = {
            "query": query,
            "mode": self.profile.normalize_mode(mode),
            "only_need_context": True,
            "top_k": limit,
        }
        response = self._send_json("POST", url, payload)
        return self._extract_results(response, fallback_query=query, limit=limit)

    def _send_json(self, method: str, url: str, payload: Dict[str, object]) -> Dict[str, object]:
        headers = {"Content-Type": "application/json"}
        if self.profile.api_key:
            headers["X-API-Key"] = self.profile.api_key
        http_request = HTTPRequest(method=method, url=url, headers=headers, body=json.dumps(payload).encode("utf-8"))
        try:
            response = self.transport(http_request)
        except LightRAGError:
            raise
        except error.HTTPError as exc:
            body = exc.read() if hasattr(exc, "read") else b""
            message = body.decode("utf-8", errors="replace").strip() or "LightRAG request failed."
            raise LightRAGError(message=message, status_code=int(exc.code))
        except error.URLError as exc:
            raise LightRAGError(message="LightRAG connection failed: {0}".format(exc.reason))

        text = response.body.decode("utf-8", errors="replace").strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise LightRAGError("LightRAG returned invalid JSON: {0}".format(exc))
        if not isinstance(parsed, dict):
            raise LightRAGError("LightRAG returned an unexpected JSON shape.")
        return parsed

    def _default_transport(self, http_request: HTTPRequest) -> HTTPResponse:
        req = request.Request(
            url=http_request.url,
            data=http_request.body,
            headers=http_request.headers,
            method=http_request.method,
        )
        with request.urlopen(req, timeout=self.profile.timeout_sec) as response:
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
    def _extract_track_id(payload: Dict[str, object]) -> str:
        candidates = [
            payload.get("track_id"),
            payload.get("id"),
            (payload.get("data") or {}).get("track_id") if isinstance(payload.get("data"), dict) else None,
            (payload.get("data") or {}).get("id") if isinstance(payload.get("data"), dict) else None,
        ]
        for item in candidates:
            value = str(item or "").strip()
            if value:
                return value
        return ""

    @staticmethod
    def _extract_results(payload: Dict[str, object], fallback_query: str, limit: int) -> List[LightRAGSearchResult]:
        collected: List[LightRAGSearchResult] = []
        queue: List[object] = [
            payload.get("chunks"),
            payload.get("results"),
            payload.get("references"),
            payload.get("context"),
            payload.get("data"),
            payload,
        ]
        seen_texts = set()

        for candidate in queue:
            if isinstance(candidate, list):
                for item in candidate:
                    result = LightRAGClient._coerce_result(item)
                    if not result or not result.text or result.text in seen_texts:
                        continue
                    seen_texts.add(result.text)
                    collected.append(result)
            elif isinstance(candidate, dict):
                nested = candidate.get("results") or candidate.get("chunks") or candidate.get("references")
                if isinstance(nested, list):
                    for item in nested:
                        result = LightRAGClient._coerce_result(item)
                        if not result or not result.text or result.text in seen_texts:
                            continue
                        seen_texts.add(result.text)
                        collected.append(result)

        answer = str(payload.get("response", "") or payload.get("result", "") or "").strip()
        if answer and answer not in seen_texts:
            collected.append(
                LightRAGSearchResult(
                    title="LightRAG response",
                    text=answer,
                    source="lightrag",
                    metadata={"retrieval_backend": "lightrag", "query": fallback_query},
                    score=0.35,
                )
            )

        return collected[:limit]

    @staticmethod
    def _coerce_result(item: object) -> Optional[LightRAGSearchResult]:
        if isinstance(item, str):
            text = item.strip()
            if not text:
                return None
            return LightRAGSearchResult(
                title="LightRAG context",
                text=text,
                source="lightrag",
                metadata={"retrieval_backend": "lightrag"},
                score=0.3,
            )
        if not isinstance(item, dict):
            return None

        text = str(
            item.get("text", "")
            or item.get("content", "")
            or item.get("chunk", "")
            or item.get("page_content", "")
            or ""
        ).strip()
        if not text:
            return None
        title = str(item.get("title", "") or item.get("document_title", "") or "LightRAG context").strip()
        source = str(item.get("source", "") or item.get("file_path", "") or "lightrag").strip()
        document_id = str(item.get("document_id", "") or item.get("id", "") or "").strip()
        metadata = dict(item.get("metadata", {})) if isinstance(item.get("metadata"), dict) else {}
        metadata["retrieval_backend"] = "lightrag"
        score = float(item.get("score", item.get("similarity", 0.3)) or 0.3)
        return LightRAGSearchResult(
            title=title or "LightRAG context",
            text=text,
            source=source,
            document_id=document_id,
            metadata=metadata,
            score=score,
        )
