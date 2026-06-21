from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class PlanStep:
    id: str
    title: str
    objective: str
    command: Optional[str] = None
    verification_hint: str = ""


@dataclass
class TaskPlan:
    task: str
    summary: str
    steps: List[PlanStep]


@dataclass
class JobRecord:
    id: str
    task: str
    summary: str
    session_id: str
    status: str
    current_step_index: int
    attempt_count: int
    retry_count: int
    rethink_count: int
    need_user_reason: str
    metadata: Dict[str, Any]
    last_heartbeat_at: float
    next_retry_at: float
    created_at: float
    updated_at: float


@dataclass
class JobStepRecord:
    job_id: str
    step_index: int
    step_id: str
    title: str
    objective: str
    command: Optional[str]
    verification_hint: str
    status: str
    attempt_count: int
    last_observation: str
    last_error: str
    updated_at: float


@dataclass
class MemoryRecord:
    id: str
    kind: str
    text: str
    metadata: Dict[str, Any]
    created_at: float
    score: float = 0.0


@dataclass
class SessionNote:
    id: str
    session_id: str
    text: str
    metadata: Dict[str, Any]
    created_at: float
    score: float = 0.0


@dataclass
class FactRecord:
    id: str
    key: str
    value: str
    metadata: Dict[str, Any]
    created_at: float
    updated_at: float
    superseded_at: float = 0.0
    active: bool = True
    score: float = 0.0


@dataclass
class KnowledgeChunk:
    id: str
    document_id: str
    title: str
    text: str
    source: str
    metadata: Dict[str, Any]
    created_at: float
    score: float = 0.0


@dataclass
class RecallBundle:
    session_notes: List[SessionNote]
    fact_records: List[FactRecord]
    long_term_memories: List[MemoryRecord]
    knowledge_chunks: List[KnowledgeChunk]
    retrieval_path: List[str] = field(default_factory=list)


@dataclass
class MemoryMoveSuggestion:
    source_layer: str
    target_layer: str
    reason: str
    action: str
    record_id: str = ""
    text: str = ""
    priority: float = 0.0


@dataclass
class SessionResolution:
    outcome_summary: str
    distilled_facts: List[str]
    successful_patterns: List[str] = field(default_factory=list)
    avoid_patterns: List[str] = field(default_factory=list)
    drop_notes: List[str] = field(default_factory=list)
    archive_candidates: List[str] = field(default_factory=list)
    reasons: List[str] = field(default_factory=list)
    maturity_score: float = 0.0
    flush_ready: bool = False
    maturity_reasons: List[str] = field(default_factory=list)


@dataclass
class BlockerInfo:
    category: str
    missing: str
    why_needed: str
    blocked_step: str
    what_to_send: str
    resume_hint: str
    detail: str = ""


@dataclass
class ExecutionEvent:
    id: str
    task: str
    step_id: str
    status: str
    observation: str
    command: Optional[str] = None
    created_at: float = 0.0


@dataclass
class UpgradeProposal:
    id: str
    signature: str
    reason: str
    suggested_change: str
    files: List[str] = field(default_factory=list)
    created_at: float = 0.0
    status: str = "pending"
