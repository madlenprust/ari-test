from __future__ import annotations

import json
import re
import sqlite3
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

from .embeddings import Embedder, HashingEmbedder, cosine_similarity, normalized_terms
from .job_state import (
    JOB_STATUS_DONE,
    JOB_STATUS_NEED_USER,
    JOB_STATUS_PAUSED,
    JOB_STATUS_QUEUED,
    JOB_STATUS_RETHINKING,
    JOB_STATUS_RETRY_WAIT,
    JOB_STATUS_RUNNING,
    JOB_STATUS_STOPPED,
    can_transition_job_status,
)
from .lightrag import LightRAGClient, LightRAGError, LightRAGProfile
from .models import (
    ExecutionEvent,
    FactRecord,
    JobRecord,
    JobStepRecord,
    KnowledgeChunk,
    MemoryRecord,
    PlanStep,
    RecallBundle,
    SessionNote,
    UpgradeProposal,
)


class MemoryStore:
    def __init__(
        self,
        db_path: Path,
        embedder: Optional[Embedder] = None,
        lightrag_profile: Optional[LightRAGProfile] = None,
        lightrag_client: Optional[LightRAGClient] = None,
    ) -> None:
        self.db_path = db_path
        self.embedder = embedder or HashingEmbedder()
        self.lightrag_profile = lightrag_profile or LightRAGProfile()
        self.lightrag_client = lightrag_client

    def initialize(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    task TEXT NOT NULL,
                    summary TEXT,
                    status TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    opened_at REAL NOT NULL,
                    closed_at REAL
                );

                CREATE TABLE IF NOT EXISTS session_notes (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    text TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    embedding_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    FOREIGN KEY(session_id) REFERENCES sessions(id)
                );

                CREATE TABLE IF NOT EXISTS long_term_memories (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    text TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    embedding_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS semantic_facts (
                    id TEXT PRIMARY KEY,
                    fact_key TEXT NOT NULL,
                    fact_value TEXT NOT NULL,
                    normalized_key TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    embedding_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    superseded_at REAL NOT NULL,
                    superseded_by TEXT NOT NULL,
                    is_active INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS knowledge_documents (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    source TEXT NOT NULL,
                    content TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS knowledge_chunks (
                    id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    source TEXT NOT NULL,
                    text TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    embedding_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    FOREIGN KEY(document_id) REFERENCES knowledge_documents(id)
                );

                CREATE TABLE IF NOT EXISTS execution_events (
                    id TEXT PRIMARY KEY,
                    task TEXT NOT NULL,
                    step_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    observation TEXT NOT NULL,
                    command TEXT,
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    task TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    current_step_index INTEGER NOT NULL,
                    attempt_count INTEGER NOT NULL,
                    retry_count INTEGER NOT NULL,
                    rethink_count INTEGER NOT NULL,
                    need_user_reason TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    last_heartbeat_at REAL NOT NULL,
                    next_retry_at REAL NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    FOREIGN KEY(session_id) REFERENCES sessions(id)
                );

                CREATE TABLE IF NOT EXISTS job_steps (
                    job_id TEXT NOT NULL,
                    step_index INTEGER NOT NULL,
                    step_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    objective TEXT NOT NULL,
                    command TEXT,
                    verification_hint TEXT NOT NULL,
                    status TEXT NOT NULL,
                    attempt_count INTEGER NOT NULL,
                    last_observation TEXT NOT NULL,
                    last_error TEXT NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (job_id, step_index),
                    FOREIGN KEY(job_id) REFERENCES jobs(id)
                );

                CREATE TABLE IF NOT EXISTS upgrade_proposals (
                    id TEXT PRIMARY KEY,
                    signature TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    suggested_change TEXT NOT NULL,
                    files_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                """
            )

    def create_session(self, task: str, metadata: Optional[Dict[str, object]] = None) -> str:
        session_id = str(uuid.uuid4())
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO sessions (id, task, summary, status, metadata_json, opened_at, closed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    task.strip(),
                    "",
                    "open",
                    json.dumps(metadata or {}, sort_keys=True),
                    time.time(),
                    None,
                ),
            )
        return session_id

    def create_job(
        self,
        task: str,
        summary: str,
        session_id: str,
        steps: List[PlanStep],
        metadata: Optional[Dict[str, object]] = None,
    ) -> JobRecord:
        current_time = time.time()
        job = JobRecord(
            id=str(uuid.uuid4()),
            task=task.strip(),
            summary=summary.strip(),
            session_id=session_id,
            status="queued",
            current_step_index=0,
            attempt_count=0,
            retry_count=0,
            rethink_count=0,
            need_user_reason="",
            metadata=metadata or {},
            last_heartbeat_at=0.0,
            next_retry_at=0.0,
            created_at=current_time,
            updated_at=current_time,
        )
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO jobs (
                    id, task, summary, session_id, status, current_step_index, attempt_count, retry_count,
                    rethink_count, need_user_reason, metadata_json, last_heartbeat_at, next_retry_at,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job.id,
                    job.task,
                    job.summary,
                    job.session_id,
                    job.status,
                    job.current_step_index,
                    job.attempt_count,
                    job.retry_count,
                    job.rethink_count,
                    job.need_user_reason,
                    json.dumps(job.metadata, sort_keys=True),
                    job.last_heartbeat_at,
                    job.next_retry_at,
                    job.created_at,
                    job.updated_at,
                ),
            )
            for index, step in enumerate(steps):
                connection.execute(
                    """
                    INSERT INTO job_steps (
                        job_id, step_index, step_id, title, objective, command, verification_hint, status,
                        attempt_count, last_observation, last_error, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        job.id,
                        index,
                        step.id,
                        step.title,
                        step.objective,
                        step.command,
                        step.verification_hint,
                        "queued",
                        0,
                        "",
                        "",
                        current_time,
                    ),
                )
        return job

    def _load_job_status(self, connection: sqlite3.Connection, job_id: str) -> Optional[str]:
        row = connection.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            return None
        return str(row[0])

    def get_job(self, job_id: str) -> Optional[JobRecord]:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT id, task, summary, session_id, status, current_step_index, attempt_count, retry_count,
                       rethink_count, need_user_reason, metadata_json, last_heartbeat_at, next_retry_at,
                       created_at, updated_at
                FROM jobs
                WHERE id = ?
                """,
                (job_id,),
            ).fetchone()
        if not row:
            return None
        return JobRecord(
            id=row[0],
            task=row[1],
            summary=row[2],
            session_id=row[3],
            status=row[4],
            current_step_index=row[5],
            attempt_count=row[6],
            retry_count=row[7],
            rethink_count=row[8],
            need_user_reason=row[9],
            metadata=json.loads(row[10]),
            last_heartbeat_at=row[11],
            next_retry_at=row[12],
            created_at=row[13],
            updated_at=row[14],
        )

    def list_jobs(self, limit: int = 50) -> List[JobRecord]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, task, summary, session_id, status, current_step_index, attempt_count, retry_count,
                       rethink_count, need_user_reason, metadata_json, last_heartbeat_at, next_retry_at,
                       created_at, updated_at
                FROM jobs
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            JobRecord(
                id=row[0],
                task=row[1],
                summary=row[2],
                session_id=row[3],
                status=row[4],
                current_step_index=row[5],
                attempt_count=row[6],
                retry_count=row[7],
                rethink_count=row[8],
                need_user_reason=row[9],
                metadata=json.loads(row[10]),
                last_heartbeat_at=row[11],
                next_retry_at=row[12],
                created_at=row[13],
                updated_at=row[14],
            )
            for row in rows
        ]

    def list_resumable_jobs(self, limit: int = 20, now: Optional[float] = None) -> List[JobRecord]:
        current_time = float(now or time.time())
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, task, summary, session_id, status, current_step_index, attempt_count, retry_count,
                       rethink_count, need_user_reason, metadata_json, last_heartbeat_at, next_retry_at,
                       created_at, updated_at
                FROM jobs
                WHERE
                    status = 'queued'
                    OR (status = 'retry_wait' AND next_retry_at <= ?)
                ORDER BY updated_at ASC
                LIMIT ?
                """,
                (current_time, limit),
            ).fetchall()
        return [
            JobRecord(
                id=row[0],
                task=row[1],
                summary=row[2],
                session_id=row[3],
                status=row[4],
                current_step_index=row[5],
                attempt_count=row[6],
                retry_count=row[7],
                rethink_count=row[8],
                need_user_reason=row[9],
                metadata=json.loads(row[10]),
                last_heartbeat_at=row[11],
                next_retry_at=row[12],
                created_at=row[13],
                updated_at=row[14],
            )
            for row in rows
        ]

    def recover_stale_jobs(self, stale_after_sec: float, now: Optional[float] = None) -> List[JobRecord]:
        if stale_after_sec <= 0:
            return []
        current_time = float(now or time.time())
        stale_before = current_time - float(stale_after_sec)
        recovered_ids: List[str] = []
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, metadata_json
                FROM jobs
                WHERE status IN (?, ?)
                  AND (last_heartbeat_at <= ? OR last_heartbeat_at = 0)
                """,
                (JOB_STATUS_RUNNING, JOB_STATUS_RETHINKING, stale_before),
            ).fetchall()
            for row in rows:
                job_id = str(row[0])
                metadata = json.loads(row[1]) if row[1] else {}
                metadata["resume_reason"] = "stale_heartbeat"
                metadata["recovered_at"] = current_time
                metadata["stale_after_sec"] = float(stale_after_sec)
                connection.execute(
                    """
                    UPDATE jobs
                    SET status = ?, metadata_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        JOB_STATUS_QUEUED,
                        json.dumps(metadata, sort_keys=True),
                        current_time,
                        job_id,
                    ),
                )
                recovered_ids.append(job_id)
        return [job for job_id in recovered_ids if (job := self.get_job(job_id)) is not None]

    def list_job_steps(self, job_id: str) -> List[JobStepRecord]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT job_id, step_index, step_id, title, objective, command, verification_hint, status,
                       attempt_count, last_observation, last_error, updated_at
                FROM job_steps
                WHERE job_id = ?
                ORDER BY step_index ASC
                """,
                (job_id,),
            ).fetchall()
        return [
            JobStepRecord(
                job_id=row[0],
                step_index=row[1],
                step_id=row[2],
                title=row[3],
                objective=row[4],
                command=row[5],
                verification_hint=row[6],
                status=row[7],
                attempt_count=row[8],
                last_observation=row[9],
                last_error=row[10],
                updated_at=row[11],
            )
            for row in rows
        ]

    def count_jobs(self, statuses: Optional[Sequence[str]] = None) -> int:
        sql = "SELECT COUNT(*) FROM jobs"
        params: List[object] = []
        if statuses:
            placeholders = ", ".join("?" for _ in statuses)
            sql += " WHERE status IN ({0})".format(placeholders)
            params.extend(statuses)
        with self._connect() as connection:
            row = connection.execute(sql, params).fetchone()
        return int(row[0]) if row else 0

    def update_job(
        self,
        job_id: str,
        *,
        status: Optional[str] = None,
        current_step_index: Optional[int] = None,
        attempt_delta: int = 0,
        retry_delta: int = 0,
        rethink_delta: int = 0,
        need_user_reason: Optional[str] = None,
        next_retry_at: Optional[float] = None,
        metadata: Optional[Dict[str, object]] = None,
        touch_heartbeat: bool = False,
    ) -> None:
        fields: List[str] = ["updated_at = ?"]
        current_time = time.time()
        params: List[object] = [current_time]
        if status is not None:
            fields.append("status = ?")
            params.append(status)
        if current_step_index is not None:
            fields.append("current_step_index = ?")
            params.append(current_step_index)
        if attempt_delta:
            fields.append("attempt_count = attempt_count + ?")
            params.append(int(attempt_delta))
        if retry_delta:
            fields.append("retry_count = retry_count + ?")
            params.append(int(retry_delta))
        if rethink_delta:
            fields.append("rethink_count = rethink_count + ?")
            params.append(int(rethink_delta))
        if need_user_reason is not None:
            fields.append("need_user_reason = ?")
            params.append(need_user_reason)
        if next_retry_at is not None:
            fields.append("next_retry_at = ?")
            params.append(float(next_retry_at))
        if metadata is not None:
            fields.append("metadata_json = ?")
            params.append(json.dumps(metadata, sort_keys=True))
        if touch_heartbeat:
            fields.append("last_heartbeat_at = ?")
            params.append(current_time)
        params.append(job_id)
        with self._connect() as connection:
            if status is not None:
                current_status = self._load_job_status(connection, job_id)
                if current_status is None:
                    raise ValueError("Job not found: {0}".format(job_id))
                if not can_transition_job_status(current_status, status):
                    raise ValueError(
                        "Invalid job status transition for {0}: {1} -> {2}".format(job_id, current_status, status)
                    )
            connection.execute(
                "UPDATE jobs SET {0} WHERE id = ?".format(", ".join(fields)),
                params,
            )

    def update_job_step(
        self,
        job_id: str,
        step_index: int,
        *,
        status: Optional[str] = None,
        attempt_count: Optional[int] = None,
        last_observation: Optional[str] = None,
        last_error: Optional[str] = None,
    ) -> None:
        fields: List[str] = ["updated_at = ?"]
        params: List[object] = [time.time()]
        if status is not None:
            fields.append("status = ?")
            params.append(status)
        if attempt_count is not None:
            fields.append("attempt_count = ?")
            params.append(int(attempt_count))
        if last_observation is not None:
            fields.append("last_observation = ?")
            params.append(last_observation)
        if last_error is not None:
            fields.append("last_error = ?")
            params.append(last_error)
        params.extend([job_id, step_index])
        with self._connect() as connection:
            connection.execute(
                "UPDATE job_steps SET {0} WHERE job_id = ? AND step_index = ?".format(", ".join(fields)),
                params,
            )

    def append_session_note(
        self,
        session_id: str,
        text: str,
        metadata: Optional[Dict[str, object]] = None,
    ) -> SessionNote:
        normalized_metadata = dict(metadata or {})
        if "compact_text" not in normalized_metadata:
            compact_text = self._build_compact_text(text, normalized_metadata)
            if compact_text:
                normalized_metadata["compact_text"] = compact_text
        note = SessionNote(
            id=str(uuid.uuid4()),
            session_id=session_id,
            text=text.strip(),
            metadata=normalized_metadata,
            created_at=time.time(),
        )
        embedding = self.embedder.embed(note.text)
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO session_notes (id, session_id, text, metadata_json, embedding_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    note.id,
                    note.session_id,
                    note.text,
                    json.dumps(normalized_metadata, sort_keys=True),
                    json.dumps(embedding),
                    note.created_at,
                ),
            )
        return note

    def list_session_notes(self, session_id: str, limit: int = 200) -> List[SessionNote]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, session_id, text, metadata_json, embedding_json, created_at
                FROM session_notes
                WHERE session_id = ?
                ORDER BY created_at ASC
                LIMIT ?
                """,
                (session_id, limit),
            ).fetchall()
        return [
            SessionNote(
                id=row[0],
                session_id=row[1],
                text=row[2],
                metadata=json.loads(row[3]),
                created_at=row[5],
            )
            for row in rows
        ]

    def get_session_task(self, session_id: str) -> str:
        with self._connect() as connection:
            row = connection.execute("SELECT task FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return str(row[0]) if row and row[0] else ""

    def search_session(self, session_id: str, query: str, limit: int = 5) -> List[SessionNote]:
        query_embedding = self.embedder.embed(query)
        query_terms = set(normalized_terms(query))
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, session_id, text, metadata_json, embedding_json, created_at
                FROM session_notes
                WHERE session_id = ?
                ORDER BY created_at DESC
                LIMIT 150
                """,
                (session_id,),
            ).fetchall()
        matches: List[SessionNote] = []
        for row in rows:
            metadata = json.loads(row[3])
            search_text = str(metadata.get("compact_text", row[2]) or row[2])
            text_terms = set(normalized_terms(search_text))
            lexical_score = self._jaccard(query_terms, text_terms)
            vector_score = cosine_similarity(query_embedding, json.loads(row[4]))
            recency_bonus = 0.06
            compact_bonus = 0.20 if metadata.get("kind") == "compact_summary" else 0.0
            compact_bonus += 0.12 if metadata.get("compact_text") and metadata.get("kind") != "compact_summary" else 0.0
            verbose_penalty = 0.08 if len(str(row[2])) > 280 and metadata.get("kind") != "compact_summary" else 0.0
            score = (0.56 * vector_score) + (0.34 * lexical_score) + recency_bonus + compact_bonus - verbose_penalty
            matches.append(
                SessionNote(
                    id=row[0],
                    session_id=row[1],
                    text=row[2],
                    metadata=metadata,
                    created_at=row[5],
                    score=score,
                )
            )
        matches.sort(key=lambda item: item.score, reverse=True)
        return matches[:limit]

    def remember(self, text: str, kind: str = "episodic", metadata: Optional[Dict[str, object]] = None) -> MemoryRecord:
        return self.remember_long_term(text=text, kind=kind, metadata=metadata)

    def remember_long_term(
        self,
        text: str,
        kind: str = "episodic",
        metadata: Optional[Dict[str, object]] = None,
    ) -> MemoryRecord:
        enriched_metadata = {
            "access_count": 0,
            "last_accessed_at": 0.0,
            "archived_to_knowledge": False,
            **(metadata or {}),
        }
        record = MemoryRecord(
            id=str(uuid.uuid4()),
            kind=kind,
            text=text.strip(),
            metadata=enriched_metadata,
            created_at=time.time(),
        )
        embedding = self.embedder.embed(record.text)
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO long_term_memories (id, kind, text, metadata_json, embedding_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    record.id,
                    record.kind,
                    record.text,
                    json.dumps(enriched_metadata, sort_keys=True),
                    json.dumps(embedding),
                    record.created_at,
                ),
            )
        return record

    def upsert_fact(
        self,
        key: str,
        value: str,
        metadata: Optional[Dict[str, object]] = None,
    ) -> FactRecord:
        fact_key = " ".join(key.strip().split())
        fact_value = " ".join(value.strip().split())
        if not fact_key or not fact_value:
            raise ValueError("Fact key and value must be non-empty.")
        normalized_key = self._normalize_fact_key(fact_key)
        created_at = time.time()
        updated_at = created_at
        payload_metadata = dict(metadata or {})
        embedding = self.embedder.embed("{0}: {1}".format(fact_key, fact_value))

        with self._connect() as connection:
            existing = connection.execute(
                """
                SELECT id, fact_key, fact_value, metadata_json, created_at, updated_at
                FROM semantic_facts
                WHERE normalized_key = ? AND is_active = 1
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (normalized_key,),
            ).fetchone()

            if existing and str(existing[2]).strip() == fact_value:
                merged_metadata = {**json.loads(existing[3]), **payload_metadata}
                connection.execute(
                    """
                    UPDATE semantic_facts
                    SET metadata_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (json.dumps(merged_metadata, sort_keys=True), updated_at, existing[0]),
                )
                return FactRecord(
                    id=existing[0],
                    key=existing[1],
                    value=existing[2],
                    metadata=merged_metadata,
                    created_at=float(existing[4]),
                    updated_at=updated_at,
                    superseded_at=0.0,
                    active=True,
                )

            new_id = str(uuid.uuid4())
            if existing:
                connection.execute(
                    """
                    UPDATE semantic_facts
                    SET is_active = 0, superseded_at = ?, superseded_by = ?
                    WHERE id = ?
                    """,
                    (updated_at, new_id, existing[0]),
                )
                payload_metadata.setdefault("supersedes_fact_id", existing[0])

            connection.execute(
                """
                INSERT INTO semantic_facts (
                    id, fact_key, fact_value, normalized_key, metadata_json, embedding_json,
                    created_at, updated_at, superseded_at, superseded_by, is_active
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id,
                    fact_key,
                    fact_value,
                    normalized_key,
                    json.dumps(payload_metadata, sort_keys=True),
                    json.dumps(embedding),
                    created_at,
                    updated_at,
                    0.0,
                    "",
                    1,
                ),
            )
        return FactRecord(
            id=new_id,
            key=fact_key,
            value=fact_value,
            metadata=payload_metadata,
            created_at=created_at,
            updated_at=updated_at,
            superseded_at=0.0,
            active=True,
        )

    def search_facts(self, query: str, limit: int = 5) -> List[FactRecord]:
        temporal_hint = self._parse_temporal_hint(query)
        query_embedding = self.embedder.embed(query)
        query_terms = set(normalized_terms(query))
        with self._connect() as connection:
            if temporal_hint.mode == "past":
                rows = connection.execute(
                    """
                    SELECT id, fact_key, fact_value, metadata_json, embedding_json, created_at, updated_at, superseded_at, is_active
                    FROM semantic_facts
                    ORDER BY updated_at DESC
                    LIMIT 300
                    """
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT id, fact_key, fact_value, metadata_json, embedding_json, created_at, updated_at, superseded_at, is_active
                    FROM semantic_facts
                    WHERE is_active = 1
                    ORDER BY updated_at DESC
                    LIMIT 300
                    """
                ).fetchall()

        matches: List[FactRecord] = []
        for row in rows:
            combined_text = "{0}: {1}".format(row[1], row[2])
            text_terms = set(normalized_terms(combined_text))
            lexical_score = self._jaccard(query_terms, text_terms)
            vector_score = cosine_similarity(query_embedding, json.loads(row[4]))
            recency_bonus = 0.06
            exact_key_bonus = 0.18 if self._normalize_fact_key(str(row[1])) in self._normalize_fact_key(query) else 0.0
            temporal_bonus = self._temporal_fact_bonus(
                temporal_hint,
                updated_at=float(row[6]),
                is_active=bool(row[8]),
                superseded_at=float(row[7] or 0.0),
            )
            score = (0.60 * vector_score) + (0.30 * lexical_score) + recency_bonus + exact_key_bonus + temporal_bonus
            if score < 0.10 and lexical_score == 0.0:
                continue
            matches.append(
                FactRecord(
                    id=row[0],
                    key=row[1],
                    value=row[2],
                    metadata=json.loads(row[3]),
                    created_at=float(row[5]),
                    updated_at=float(row[6]),
                    superseded_at=float(row[7] or 0.0),
                    active=bool(row[8]),
                    score=score,
                )
            )

        matches.sort(key=lambda item: item.score, reverse=True)
        return matches[:limit]

    def search(self, query: str, limit: int = 5, kind: Optional[str] = None) -> List[MemoryRecord]:
        return self.search_long_term(query=query, limit=limit, kind=kind)

    def search_long_term(self, query: str, limit: int = 5, kind: Optional[str] = None) -> List[MemoryRecord]:
        temporal_hint = self._parse_temporal_hint(query)
        query_embedding = self.embedder.embed(query)
        query_terms = set(normalized_terms(query))
        sql = "SELECT id, kind, text, metadata_json, embedding_json, created_at FROM long_term_memories"
        params: List[object] = []
        if kind:
            sql += " WHERE kind = ?"
            params.append(kind)
        sql += " ORDER BY created_at DESC LIMIT 500"

        matches: List[MemoryRecord] = []
        with self._connect() as connection:
            rows = connection.execute(sql, params).fetchall()

        for row in rows:
            metadata = json.loads(row[3])
            text_terms = set(normalized_terms(row[2]))
            lexical_score = self._jaccard(query_terms, text_terms)
            vector_score = cosine_similarity(query_embedding, json.loads(row[4]))
            kind_bonus = 0.18 if row[1] == "semantic" else 0.0
            summary_penalty = 0.10 if str(row[2]).startswith("Task accepted:") else 0.0
            archive_penalty = 0.06 if metadata.get("archived_to_knowledge") else 0.0
            lesson_bonus = self._lesson_bonus(query_terms, metadata)
            temporal_bonus = self._temporal_record_bonus(temporal_hint, created_at=float(row[5]))
            score = (0.58 * vector_score) + (0.30 * lexical_score) + kind_bonus - summary_penalty
            score = score - archive_penalty + lesson_bonus + temporal_bonus
            matches.append(
                MemoryRecord(
                    id=row[0],
                    kind=row[1],
                    text=row[2],
                    metadata=metadata,
                    created_at=row[5],
                    score=score,
                )
            )

        matches.sort(key=lambda item: item.score, reverse=True)
        top_matches = matches[:limit]
        for record in top_matches:
            updated_metadata = dict(record.metadata)
            updated_metadata["access_count"] = int(updated_metadata.get("access_count", 0)) + 1
            updated_metadata["last_accessed_at"] = time.time()
            record.metadata = updated_metadata
            self._update_long_term_metadata(record.id, updated_metadata)
        return top_matches

    def get_long_term_memory(self, memory_id: str) -> Optional[MemoryRecord]:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT id, kind, text, metadata_json, embedding_json, created_at
                FROM long_term_memories
                WHERE id = ?
                """,
                (memory_id,),
            ).fetchone()
        if not row:
            return None
        return MemoryRecord(
            id=row[0],
            kind=row[1],
            text=row[2],
            metadata=json.loads(row[3]),
            created_at=row[5],
            score=0.0,
        )

    def list_long_term_memories(self, limit: int = 200) -> List[MemoryRecord]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, kind, text, metadata_json, embedding_json, created_at
                FROM long_term_memories
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            MemoryRecord(
                id=row[0],
                kind=row[1],
                text=row[2],
                metadata=json.loads(row[3]),
                created_at=row[5],
                score=0.0,
            )
            for row in rows
        ]

    def close_session(
        self,
        session_id: str,
        outcome_summary: str,
        distilled_facts: Optional[Iterable[str]] = None,
        metadata: Optional[Dict[str, object]] = None,
    ) -> List[MemoryRecord]:
        promoted: List[MemoryRecord] = []
        promoted.append(
            self.remember_long_term(
                text="Resolved session outcome: {0}".format(outcome_summary.strip()),
                kind="episodic",
                metadata={"session_id": session_id, **(metadata or {})},
            )
        )
        for fact in distilled_facts or []:
            promoted.append(
                self.remember_long_term(
                    text=fact.strip(),
                    kind="semantic",
                    metadata={"session_id": session_id, **(metadata or {})},
                )
            )

        with self._connect() as connection:
            connection.execute(
                """
                UPDATE sessions
                SET summary = ?, status = ?, metadata_json = ?, closed_at = ?
                WHERE id = ?
                """,
                (
                    outcome_summary.strip(),
                    "closed",
                    json.dumps(metadata or {}, sort_keys=True),
                    time.time(),
                    session_id,
                ),
            )
            connection.execute("DELETE FROM session_notes WHERE session_id = ?", (session_id,))
        return promoted

    def clear_session(self, session_id: str) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM session_notes WHERE session_id = ?", (session_id,))

    def session_note_count(self, session_id: str) -> int:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT COUNT(*) FROM session_notes WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return int(row[0]) if row else 0

    def ingest_document(
        self,
        title: str,
        content: str,
        source: str = "",
        metadata: Optional[Dict[str, object]] = None,
        chunk_chars: int = 900,
        overlap: int = 120,
    ) -> int:
        document_id = str(uuid.uuid4())
        created_at = time.time()
        chunks = self._chunk_text(content, chunk_chars=chunk_chars, overlap=overlap)
        merged_metadata = dict(metadata or {})
        merged_metadata.setdefault("graph_topic", self._derive_graph_topic(title, merged_metadata, source))
        if self._uses_remote_knowledge():
            try:
                track_id = self.lightrag_client.ingest_text(
                    title=title,
                    text=content,
                    source=source,
                    metadata=merged_metadata,
                )
                if track_id:
                    merged_metadata["lightrag_track_id"] = track_id
                merged_metadata["knowledge_backend"] = "lightrag"
            except LightRAGError as exc:
                merged_metadata["lightrag_sync_error"] = str(exc)
                merged_metadata["knowledge_backend"] = "local-fallback"
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO knowledge_documents (id, title, source, content, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    document_id,
                    title.strip(),
                    source.strip(),
                    content,
                    json.dumps(merged_metadata, sort_keys=True),
                    created_at,
                ),
            )
            for index, chunk in enumerate(chunks):
                connection.execute(
                    """
                    INSERT INTO knowledge_chunks (
                        id, document_id, title, source, text, metadata_json, embedding_json, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(uuid.uuid4()),
                        document_id,
                        title.strip(),
                        source.strip(),
                        chunk,
                        json.dumps({"chunk_index": index, "chunk_count": len(chunks), **merged_metadata}, sort_keys=True),
                        json.dumps(self.embedder.embed(chunk)),
                        created_at,
                    ),
                )
        return len(chunks)

    def remember_knowledge(
        self,
        text: str,
        title: str = "Manual memory",
        source: str = "manual",
        metadata: Optional[Dict[str, object]] = None,
    ) -> int:
        return self.ingest_document(
            title=title,
            content=text,
            source=source,
            metadata=metadata,
        )

    def remember_lesson(
        self,
        topic: str,
        summary: str,
        do_steps: Iterable[str],
        avoid_steps: Iterable[str],
        source: str = "lesson",
        metadata: Optional[Dict[str, object]] = None,
    ) -> int:
        do_block = [step.strip() for step in do_steps if step.strip()]
        avoid_block = [step.strip() for step in avoid_steps if step.strip()]
        sections = [
            "TOPIC\n{0}".format(topic.strip()),
            "SUMMARY\n{0}".format(summary.strip()),
            "DO\n{0}".format("\n".join("- {0}".format(step) for step in do_block) or "- No confirmed steps captured."),
            "AVOID\n{0}".format(
                "\n".join("- {0}".format(step) for step in avoid_block) or "- No avoid-patterns captured."
            ),
        ]
        lesson_text = "\n\n".join(sections)
        lesson_metadata = {
            "memory_shape": "lesson",
            "topic": topic.strip().lower(),
            "has_do": bool(do_block),
            "has_avoid": bool(avoid_block),
            **(metadata or {}),
        }
        return self.remember_knowledge(
            text=lesson_text,
            title="Lesson: {0}".format(topic.strip() or "untitled"),
            source=source,
            metadata=lesson_metadata,
        )

    def archive_long_term_memory(
        self,
        memory_id: str,
        title: Optional[str] = None,
        source: str = "long-term",
        metadata: Optional[Dict[str, object]] = None,
    ) -> int:
        record = self.get_long_term_memory(memory_id)
        if not record:
            raise ValueError("Long-term memory not found: {0}".format(memory_id))
        archive_metadata = {
            **(record.metadata or {}),
            **(metadata or {}),
            "archived_from": "long-term",
            "archived_memory_id": memory_id,
        }
        chunk_count = self.ingest_document(
            title=title or record.text[:60] or "Archived memory",
            content=record.text,
            source=source,
            metadata=archive_metadata,
        )
        updated_metadata = dict(record.metadata)
        updated_metadata["archived_to_knowledge"] = True
        updated_metadata["archived_at"] = time.time()
        self._update_long_term_metadata(memory_id, updated_metadata)
        return chunk_count

    def search_knowledge(self, query: str, limit: int = 5, mode: str = "mix") -> List[KnowledgeChunk]:
        if self._uses_remote_knowledge():
            remote_matches = self._search_knowledge_remote(query, limit=limit, mode=mode)
            if remote_matches:
                return remote_matches

        query_embedding = self.embedder.embed(query)
        query_terms = set(normalized_terms(query))
        selected_mode = self.lightrag_profile.normalize_mode(mode)

        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, document_id, title, source, text, metadata_json, embedding_json, created_at
                FROM knowledge_chunks
                ORDER BY created_at DESC
                LIMIT 1200
                """
            ).fetchall()

        matches: List[KnowledgeChunk] = []
        for row in rows:
            title_terms = set(normalized_terms(row[2]))
            text_terms = set(normalized_terms(row[4]))
            lexical_score = self._jaccard(query_terms, text_terms)
            title_score = self._jaccard(query_terms, title_terms)
            vector_score = cosine_similarity(query_embedding, json.loads(row[6]))
            score = self._knowledge_score(
                vector_score=vector_score,
                lexical_score=lexical_score,
                title_score=title_score,
                mode=selected_mode,
            )
            if score < 0.10 and lexical_score == 0.0 and title_score == 0.0:
                continue
            matches.append(
                KnowledgeChunk(
                    id=row[0],
                    document_id=row[1],
                    title=row[2],
                    source=row[3],
                    text=row[4],
                    metadata=json.loads(row[5]),
                    created_at=row[7],
                    score=score,
                )
            )

        matches.sort(key=lambda item: item.score, reverse=True)
        return self._expand_local_knowledge_graph(matches, limit=limit)

    def recall_hierarchy(
        self,
        query: str,
        session_id: Optional[str] = None,
        short_limit: int = 4,
        long_limit: int = 4,
        knowledge_limit: int = 4,
        knowledge_mode: str = "mix",
    ) -> RecallBundle:
        retrieval_path: List[str] = []
        session_notes: List[SessionNote] = []
        fact_records: List[FactRecord] = []
        long_term_memories: List[MemoryRecord] = []
        knowledge_chunks: List[KnowledgeChunk] = []

        if session_id:
            session_notes = self.search_session(session_id, query, limit=short_limit)
            if session_notes:
                retrieval_path.append("short-term")

        need_facts = not session_notes or session_notes[0].score < 0.44
        if need_facts:
            fact_records = self.search_facts(query, limit=max(2, min(knowledge_limit, 4)))
            if fact_records:
                retrieval_path.append("fact-memory")

        need_long_term = (not session_notes or session_notes[0].score < 0.36) and (not fact_records or fact_records[0].score < 0.34)
        if need_long_term:
            long_term_memories = self.search_long_term(query, limit=long_limit)
            if long_term_memories:
                retrieval_path.append("long-term")

        need_knowledge = (
            (not session_notes and not fact_records and not long_term_memories)
            or (session_notes and session_notes[0].score < 0.24)
            or (fact_records and fact_records[0].score < 0.22)
            or (long_term_memories and long_term_memories[0].score < 0.20)
        )
        if need_knowledge:
            knowledge_chunks = self.search_knowledge(query, limit=knowledge_limit, mode=knowledge_mode)
            if knowledge_chunks:
                backend = str(knowledge_chunks[0].metadata.get("retrieval_backend", "") or "")
                retrieval_path.append("lightrag-remote" if backend == "lightrag" else "lightrag-style")
                if any(chunk.metadata.get("graph_link_reason") for chunk in knowledge_chunks):
                    retrieval_path.append("knowledge-graph")

        return RecallBundle(
            session_notes=session_notes,
            fact_records=fact_records,
            long_term_memories=long_term_memories,
            knowledge_chunks=knowledge_chunks,
            retrieval_path=retrieval_path,
        )

    def record_event(
        self,
        task: str,
        step_id: str,
        status: str,
        observation: str,
        command: Optional[str] = None,
    ) -> ExecutionEvent:
        event = ExecutionEvent(
            id=str(uuid.uuid4()),
            task=task,
            step_id=step_id,
            status=status,
            observation=observation.strip(),
            command=command,
            created_at=time.time(),
        )
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO execution_events (id, task, step_id, status, observation, command, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.id,
                    event.task,
                    event.step_id,
                    event.status,
                    event.observation,
                    event.command,
                    event.created_at,
                ),
            )
        return event

    def recent_events(self, limit: int = 12) -> List[ExecutionEvent]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, task, step_id, status, observation, command, created_at
                FROM execution_events
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            ExecutionEvent(
                id=row[0],
                task=row[1],
                step_id=row[2],
                status=row[3],
                observation=row[4],
                command=row[5],
                created_at=row[6],
            )
            for row in rows
        ]

    def recent_events_for_task(self, task: str, limit: int = 8) -> List[ExecutionEvent]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, task, step_id, status, observation, command, created_at
                FROM execution_events
                WHERE task = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (task, limit),
            ).fetchall()
        return [
            ExecutionEvent(
                id=row[0],
                task=row[1],
                step_id=row[2],
                status=row[3],
                observation=row[4],
                command=row[5],
                created_at=row[6],
            )
            for row in rows
        ]

    def create_upgrade_proposal(
        self,
        signature: str,
        reason: str,
        suggested_change: str,
        files: Optional[Iterable[str]] = None,
    ) -> UpgradeProposal:
        proposal = UpgradeProposal(
            id=str(uuid.uuid4()),
            signature=signature.strip(),
            reason=reason.strip(),
            suggested_change=suggested_change.strip(),
            files=list(files or []),
            created_at=time.time(),
        )
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO upgrade_proposals (
                    id, signature, reason, suggested_change, files_json, status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    proposal.id,
                    proposal.signature,
                    proposal.reason,
                    proposal.suggested_change,
                    json.dumps(proposal.files),
                    proposal.status,
                    proposal.created_at,
                ),
            )
        return proposal

    def list_upgrade_proposals(self, status: str = "pending") -> List[UpgradeProposal]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, signature, reason, suggested_change, files_json, status, created_at
                FROM upgrade_proposals
                WHERE status = ?
                ORDER BY created_at DESC
                """,
                (status,),
            ).fetchall()
        return [
            UpgradeProposal(
                id=row[0],
                signature=row[1],
                reason=row[2],
                suggested_change=row[3],
                files=json.loads(row[4]),
                status=row[5],
                created_at=row[6],
            )
            for row in rows
        ]

    def _uses_remote_knowledge(self) -> bool:
        return bool(self.lightrag_client) and self.lightrag_profile.uses_remote()

    def _search_knowledge_remote(self, query: str, limit: int = 5, mode: str = "mix") -> List[KnowledgeChunk]:
        if not self._uses_remote_knowledge():
            return []
        try:
            results = self.lightrag_client.query(query, mode=mode, limit=limit)
        except LightRAGError:
            return []

        matches: List[KnowledgeChunk] = []
        created_at = time.time()
        for index, item in enumerate(results[:limit]):
            metadata = dict(item.metadata or {})
            metadata["retrieval_backend"] = "lightrag"
            metadata.setdefault("remote_rank", index)
            matches.append(
                KnowledgeChunk(
                    id=item.document_id or "lightrag-{0}".format(index),
                    document_id=item.document_id or "lightrag",
                    title=item.title or "LightRAG context",
                    source=item.source or "lightrag",
                    text=item.text,
                    metadata=metadata,
                    created_at=created_at,
                    score=item.score,
                )
            )
        return matches

    def _expand_local_knowledge_graph(self, ranked_matches: List[KnowledgeChunk], limit: int = 5) -> List[KnowledgeChunk]:
        if not ranked_matches:
            return []
        effective_limit = max(1, min(limit, len(ranked_matches)))
        primary_target = min(len(ranked_matches), max(1, effective_limit - 2 if effective_limit > 2 else 1))
        selected = [self._clone_knowledge_chunk(item) for item in ranked_matches[:primary_target]]
        selected_ids = {item.id for item in selected}

        linked_candidates: List[tuple[float, KnowledgeChunk]] = []
        for candidate in ranked_matches[primary_target:]:
            relation_score, relation_reason = self._knowledge_graph_relation(candidate, selected)
            if relation_score <= 0.0:
                continue
            clone = self._clone_knowledge_chunk(candidate)
            clone.metadata["graph_link_reason"] = relation_reason
            clone.metadata["graph_relation_score"] = relation_score
            linked_candidates.append(((candidate.score * 0.75) + relation_score, clone))

        linked_candidates.sort(key=lambda item: item[0], reverse=True)
        for _, candidate in linked_candidates:
            if len(selected) >= effective_limit:
                break
            if candidate.id in selected_ids:
                continue
            selected.append(candidate)
            selected_ids.add(candidate.id)

        if len(selected) < effective_limit:
            for candidate in ranked_matches[primary_target:]:
                if len(selected) >= effective_limit:
                    break
                if candidate.id in selected_ids:
                    continue
                selected.append(self._clone_knowledge_chunk(candidate))
                selected_ids.add(candidate.id)
        return selected[:effective_limit]

    def _knowledge_graph_relation(self, candidate: KnowledgeChunk, anchors: List[KnowledgeChunk]) -> tuple[float, str]:
        best_score = 0.0
        best_reason = ""
        candidate_metadata = candidate.metadata or {}
        candidate_topic = str(candidate_metadata.get("graph_topic", "")).strip().lower()
        candidate_source = candidate.source.strip().lower()
        candidate_title = candidate.title.strip().lower()
        candidate_index = self._chunk_index(candidate)

        for anchor in anchors:
            score = 0.0
            reasons: List[str] = []
            anchor_metadata = anchor.metadata or {}
            anchor_topic = str(anchor_metadata.get("graph_topic", "")).strip().lower()
            anchor_source = anchor.source.strip().lower()
            anchor_title = anchor.title.strip().lower()
            anchor_index = self._chunk_index(anchor)

            if candidate.document_id == anchor.document_id:
                score += 0.26
                reasons.append("same-document")
                if candidate_index >= 0 and anchor_index >= 0 and abs(candidate_index - anchor_index) == 1:
                    score += 0.22
                    reasons.append("adjacent-chunk")
                elif candidate_index >= 0 and anchor_index >= 0 and abs(candidate_index - anchor_index) <= 2:
                    score += 0.12
                    reasons.append("nearby-chunk")
            if candidate_topic and anchor_topic and candidate_topic == anchor_topic and candidate.document_id != anchor.document_id:
                score += 0.24
                reasons.append("same-topic")
            if candidate_source and anchor_source and candidate_source == anchor_source and candidate.document_id != anchor.document_id:
                score += 0.10
                reasons.append("same-source")
            if candidate_title and anchor_title and candidate_title == anchor_title and candidate.document_id != anchor.document_id:
                score += 0.08
                reasons.append("same-title")

            if score > best_score:
                best_score = score
                best_reason = ", ".join(reasons)

        if best_score < 0.18:
            return 0.0, ""
        return best_score, best_reason

    @staticmethod
    def _clone_knowledge_chunk(chunk: KnowledgeChunk) -> KnowledgeChunk:
        return KnowledgeChunk(
            id=chunk.id,
            document_id=chunk.document_id,
            title=chunk.title,
            text=chunk.text,
            source=chunk.source,
            metadata=dict(chunk.metadata or {}),
            created_at=chunk.created_at,
            score=chunk.score,
        )

    @staticmethod
    def _chunk_index(chunk: KnowledgeChunk) -> int:
        try:
            return int((chunk.metadata or {}).get("chunk_index", -1))
        except (TypeError, ValueError):
            return -1

    def _update_long_term_metadata(self, memory_id: str, metadata: Dict[str, object]) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE long_term_memories
                SET metadata_json = ?
                WHERE id = ?
                """,
                (json.dumps(metadata, sort_keys=True), memory_id),
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    @staticmethod
    def _jaccard(left: set, right: set) -> float:
        if not left or not right:
            return 0.0
        union = left | right
        if not union:
            return 0.0
        return len(left & right) / len(union)

    @staticmethod
    def _chunk_text(text: str, chunk_chars: int = 900, overlap: int = 120) -> List[str]:
        cleaned = " ".join(text.split())
        if not cleaned:
            return []
        if len(cleaned) <= chunk_chars:
            return [cleaned]

        chunks: List[str] = []
        start = 0
        while start < len(cleaned):
            end = min(len(cleaned), start + chunk_chars)
            chunks.append(cleaned[start:end].strip())
            if end >= len(cleaned):
                break
            start = max(end - overlap, start + 1)
        return chunks

    @staticmethod
    def _derive_graph_topic(title: str, metadata: Dict[str, object], source: str) -> str:
        explicit_topic = str(metadata.get("topic", "")).strip().lower()
        if explicit_topic:
            return explicit_topic[:80]
        title_terms = [term for term in normalized_terms(title) if len(term) > 2]
        if title_terms:
            return " ".join(title_terms[:4])[:80]
        source_terms = [term for term in normalized_terms(source) if len(term) > 2]
        if source_terms:
            return " ".join(source_terms[:4])[:80]
        return ""

    @staticmethod
    def _build_compact_text(text: str, metadata: Dict[str, object]) -> str:
        kind = str(metadata.get("kind", "")).strip().lower()
        if kind == "compact_summary":
            return ""
        cleaned = " ".join(text.strip().split())
        if not cleaned:
            return ""
        explicit_status = str(metadata.get("status", "")).strip().lower()
        if len(cleaned) <= 180 and not explicit_status and kind not in {"conversation", "working_note"}:
            return ""

        match = re.match(r"^Step\s+(.+?)\s+\[([^\]]+)\]:\s*(.+)$", cleaned)
        if match:
            step_title = match.group(1).strip()
            status = match.group(2).strip().lower()
            note_text = match.group(3).strip()
            return "STEP: {0} | STATUS: {1} | NOTE: {2}".format(
                MemoryStore._limit_text(step_title, 60),
                status,
                MemoryStore._limit_text(note_text, 120),
            )

        if explicit_status:
            return "STATUS: {0} | NOTE: {1}".format(
                explicit_status,
                MemoryStore._limit_text(cleaned, 140),
            )

        label = "NOTE"
        if kind == "conversation":
            label = "CONTEXT"
        elif kind == "working_note":
            label = "WORK"
        return "{0}: {1}".format(label, MemoryStore._limit_text(cleaned, 150))

    @staticmethod
    def _limit_text(text: str, limit: int = 160) -> str:
        cleaned = " ".join(text.strip().split())
        if len(cleaned) <= limit:
            return cleaned
        return cleaned[: max(0, limit - 3)] + "..."

    @staticmethod
    def _normalize_fact_key(text: str) -> str:
        return " ".join(normalized_terms(text))[:120]

    @staticmethod
    def _parse_temporal_hint(query: str) -> "_TemporalHint":
        lowered = " ".join(query.strip().lower().split())
        current_markers = ("now", "current", "currently", "today", "latest", "сейчас", "текущ", "теперь")
        past_markers = (
            "before",
            "earlier",
            "previously",
            "used to",
            "history",
            "month ago",
            "week ago",
            "yesterday",
            "last ",
            "раньше",
            "до этого",
            "месяц назад",
            "неделю назад",
            "вчера",
            "тогда",
        )
        recent_markers = ("recent", "recently", "lately", "this week", "this month", "недавно", "на днях")
        if any(marker in lowered for marker in current_markers):
            return _TemporalHint(mode="current", query=lowered)
        if any(marker in lowered for marker in past_markers):
            return _TemporalHint(mode="past", query=lowered)
        if any(marker in lowered for marker in recent_markers):
            return _TemporalHint(mode="recent", query=lowered)
        return _TemporalHint(mode="none", query=lowered)

    @staticmethod
    def _temporal_fact_bonus(temporal_hint: "_TemporalHint", updated_at: float, is_active: bool, superseded_at: float) -> float:
        now = time.time()
        age_hours = max(0.0, (now - updated_at) / 3600.0)
        if temporal_hint.mode == "current":
            return (0.12 if is_active else -0.12) + (0.06 if age_hours < 24 else 0.0)
        if temporal_hint.mode == "past":
            return (0.18 if not is_active or superseded_at > 0 else -0.04) + (0.05 if age_hours > 24 else 0.0)
        if temporal_hint.mode == "recent":
            return 0.10 if age_hours < 72 else -0.04
        return 0.0

    @staticmethod
    def _temporal_record_bonus(temporal_hint: "_TemporalHint", created_at: float) -> float:
        now = time.time()
        age_hours = max(0.0, (now - created_at) / 3600.0)
        if temporal_hint.mode == "current":
            return 0.06 if age_hours < 72 else -0.03
        if temporal_hint.mode == "recent":
            return 0.10 if age_hours < 168 else -0.04
        if temporal_hint.mode == "past":
            return 0.08 if age_hours > 168 else -0.02
        return 0.0


    @staticmethod
    def _knowledge_score(
        vector_score: float,
        lexical_score: float,
        title_score: float,
        mode: str,
    ) -> float:
        if mode == "naive":
            return (0.74 * vector_score) + (0.18 * lexical_score) + (0.08 * title_score)
        if mode == "local":
            return (0.38 * vector_score) + (0.42 * lexical_score) + (0.20 * title_score)
        if mode == "global":
            return (0.58 * vector_score) + (0.17 * lexical_score) + (0.25 * title_score)
        if mode == "hybrid":
            return (0.50 * vector_score) + (0.30 * lexical_score) + (0.20 * title_score)
        return max(
            (0.74 * vector_score) + (0.18 * lexical_score) + (0.08 * title_score),
            (0.38 * vector_score) + (0.42 * lexical_score) + (0.20 * title_score),
            (0.58 * vector_score) + (0.17 * lexical_score) + (0.25 * title_score),
            (0.50 * vector_score) + (0.30 * lexical_score) + (0.20 * title_score),
        ) + (0.04 if vector_score > 0 and lexical_score > 0 else 0.0)

    @staticmethod
    def _lesson_bonus(query_terms: set, metadata: Dict[str, object]) -> float:
        role = str(metadata.get("lesson_role", "")).strip().lower()
        if not role:
            return 0.0
        avoid_terms = {"avoid", "wrong", "dont", "don't", "not", "mistake", "fail", "failed", "error", "anti"}
        do_terms = {"do", "right", "correct", "how", "steps", "use", "proper"}
        if role == "avoid" and query_terms & avoid_terms:
            return 0.22
        if role == "do" and query_terms & do_terms:
            return 0.18
        return 0.05


@dataclass
class _TemporalHint:
    mode: str = "none"
    query: str = ""
