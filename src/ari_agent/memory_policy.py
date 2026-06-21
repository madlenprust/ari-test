from __future__ import annotations

from collections import Counter
from typing import Iterable, List

from .models import MemoryMoveSuggestion, MemoryRecord, SessionNote, SessionResolution


PROMOTE_KEYWORDS = (
    "verified",
    "resolved",
    "decision",
    "chosen",
    "use ",
    "store",
    "path",
    "file",
    "endpoint",
    "constraint",
    "must",
    "should",
)

DROP_KEYWORDS = (
    "maybe",
    "todo",
    "investigate",
    "question",
    "planned step only",
    "hypothesis",
)


class MemoryPolicy:
    """Heuristics for deciding what deserves promotion or archival."""
    FLUSH_READY_THRESHOLD = 0.45

    def resolve_session(
        self,
        notes: Iterable[SessionNote],
        outcome_summary: str = "",
    ) -> SessionResolution:
        ordered = sorted(notes, key=lambda item: item.created_at)
        facts: List[str] = []
        successful_patterns: List[str] = []
        avoid_patterns: List[str] = []
        drop_notes: List[str] = []
        archive_candidates: List[str] = []
        reasons: List[str] = []
        maturity_reasons: List[str] = []
        verified_count = 0
        compact_summary_count = 0
        pinned_count = 0

        for note in ordered:
            effective_text = self._effective_text(note)
            lowered = effective_text.lower()
            if note.metadata.get("internal_only") and note.metadata.get("kind") not in {"compact_summary"}:
                continue
            if note.metadata.get("status") == "verified":
                verified_count += 1
            if note.metadata.get("kind") == "compact_summary":
                compact_summary_count += 1
            if note.metadata.get("pin_to_long_term") or note.metadata.get("pin_to_knowledge"):
                pinned_count += 1
            if self._is_noise(lowered):
                drop_notes.append(note.id)
                continue
            compact_facts = self._facts_from_compact_summary(note)
            for compact_fact in compact_facts:
                if compact_fact not in facts:
                    facts.append(compact_fact)
            if self._is_promotable(note):
                normalized = self._normalize_fact(effective_text)
                if normalized not in facts:
                    facts.append(normalized)
            success = self._extract_success_pattern(note)
            if success and success not in successful_patterns:
                successful_patterns.append(success)
            avoid = self._extract_avoid_pattern(note)
            if avoid and avoid not in avoid_patterns:
                avoid_patterns.append(avoid)
            if len(note.text) > 320 or note.metadata.get("pin_to_knowledge"):
                archive_candidates.append(note.text)

        if not outcome_summary:
            outcome_summary = self._guess_outcome(ordered)
        if facts:
            reasons.append("Promote only verified decisions, constraints, and resolved outcomes.")
        if drop_notes:
            reasons.append("Drop speculative or redundant scratchpad notes from short-term memory.")
        if archive_candidates:
            reasons.append("Archive bulky or explicitly pinned notes into large knowledge memory.")

        maturity_score = 0.0
        if facts:
            maturity_score += 0.24
            maturity_reasons.append("distilled facts are available")
        if successful_patterns:
            maturity_score += 0.14
            maturity_reasons.append("a reusable success pattern was captured")
        if avoid_patterns:
            maturity_score += 0.10
            maturity_reasons.append("a failure pattern worth preserving was captured")
        if verified_count:
            maturity_score += 0.14
            maturity_reasons.append("verified notes exist")
        if compact_summary_count:
            maturity_score += 0.12
            maturity_reasons.append("a compact summary exists for the session")
        if outcome_summary and outcome_summary != "Session resolved with no distilled outcome.":
            maturity_score += 0.12
            maturity_reasons.append("an outcome summary exists")
        if archive_candidates:
            maturity_score += 0.08
            maturity_reasons.append("bulky reference material is ready for archival")
        if pinned_count:
            maturity_score += 0.10
            maturity_reasons.append("the user or runtime explicitly pinned session content")
        if len(ordered) >= 4 and not facts and not verified_count:
            maturity_score -= 0.10
            maturity_reasons.append("the session is active but still mostly exploratory")
        if drop_notes and not facts and not successful_patterns and not avoid_patterns:
            maturity_score -= 0.12
            maturity_reasons.append("remaining content is still mostly noise or speculation")

        maturity_score = max(0.0, min(1.0, maturity_score))
        flush_ready = maturity_score >= self.FLUSH_READY_THRESHOLD

        return SessionResolution(
            outcome_summary=outcome_summary or "Session resolved with no distilled outcome.",
            distilled_facts=facts[:10],
            successful_patterns=successful_patterns[:8],
            avoid_patterns=avoid_patterns[:8],
            drop_notes=drop_notes,
            archive_candidates=archive_candidates[:8],
            reasons=reasons,
            maturity_score=maturity_score,
            flush_ready=flush_ready,
            maturity_reasons=maturity_reasons[:6],
        )

    def review_long_term(self, records: Iterable[MemoryRecord]) -> List[MemoryMoveSuggestion]:
        suggestions: List[MemoryMoveSuggestion] = []
        for record in records:
            metadata = record.metadata or {}
            access_count = int(metadata.get("access_count", 0))
            archived = bool(metadata.get("archived_to_knowledge"))
            text = record.text.strip()
            score = self._archive_priority(record)

            if archived:
                continue
            if len(text) > 380:
                suggestions.append(
                    MemoryMoveSuggestion(
                        source_layer="long-term",
                        target_layer="knowledge",
                        action="archive",
                        record_id=record.id,
                        text=text,
                        reason="Long-term memory item is large enough to behave like reference material.",
                        priority=score + 0.20,
                    )
                )
            elif access_count <= 1 and metadata.get("topic_density", 0) >= 3:
                suggestions.append(
                    MemoryMoveSuggestion(
                        source_layer="long-term",
                        target_layer="knowledge",
                        action="archive",
                        record_id=record.id,
                        text=text,
                        reason="Record looks archival and clustered with related topic entries.",
                        priority=score,
                    )
                )
        suggestions.sort(key=lambda item: item.priority, reverse=True)
        return suggestions

    def summarize_topic_density(self, records: Iterable[MemoryRecord]) -> Counter:
        counter: Counter = Counter()
        for record in records:
            topic = str(record.metadata.get("topic", "")).strip().lower()
            if topic:
                counter[topic] += 1
        return counter

    @staticmethod
    def should_force_knowledge(text: str) -> bool:
        lowered = text.lower()
        return any(marker in lowered for marker in ("remember this", "save this", "index this", "archive this"))

    def _is_promotable(self, note: SessionNote) -> bool:
        lowered = self._effective_text(note).lower()
        if note.metadata.get("pin_to_long_term"):
            return True
        if note.metadata.get("status") == "verified":
            return True
        if note.metadata.get("kind") == "compact_summary":
            return False
        return any(keyword in lowered for keyword in PROMOTE_KEYWORDS)

    @staticmethod
    def _normalize_fact(text: str) -> str:
        fact = " ".join(text.strip().split())
        if fact.lower().startswith("step "):
            return fact
        return fact[:260]

    @staticmethod
    def _is_noise(text: str) -> bool:
        return any(keyword in text for keyword in DROP_KEYWORDS)

    @staticmethod
    def _guess_outcome(notes: List[SessionNote]) -> str:
        for note in reversed(notes):
            effective_text = MemoryPolicy._effective_text(note)
            if "resolved" in effective_text.lower() or "verified" in effective_text.lower():
                return effective_text[:260]
        if notes:
            return MemoryPolicy._effective_text(notes[-1])[:260]
        return ""

    @staticmethod
    def _extract_success_pattern(note: SessionNote) -> str:
        effective_text = MemoryPolicy._effective_text(note)
        lowered = effective_text.lower()
        if note.metadata.get("status") == "verified" or "verified" in lowered or "resolved" in lowered:
            return MemoryPolicy._trim_step_prefix(effective_text)
        if " use " in lowered or lowered.startswith("use "):
            return MemoryPolicy._trim_step_prefix(effective_text)
        return ""

    @staticmethod
    def _extract_avoid_pattern(note: SessionNote) -> str:
        effective_text = MemoryPolicy._effective_text(note)
        lowered = effective_text.lower()
        if note.metadata.get("status") == "failed":
            return MemoryPolicy._trim_step_prefix(effective_text)
        if "execution error" in lowered or "failed" in lowered or "error" in lowered:
            return MemoryPolicy._trim_step_prefix(effective_text)
        if "do not" in lowered or "don't" in lowered or "avoid" in lowered:
            return MemoryPolicy._trim_step_prefix(effective_text)
        return ""

    @staticmethod
    def _effective_text(note: SessionNote) -> str:
        return str(note.metadata.get("compact_text", note.text) or note.text)

    @staticmethod
    def _facts_from_compact_summary(note: SessionNote) -> List[str]:
        if note.metadata.get("kind") != "compact_summary":
            return []
        facts: List[str] = []
        for raw_line in str(note.text).splitlines():
            line = raw_line.strip()
            if line.startswith("DONE:"):
                fact = line[5:].strip()
                if fact:
                    facts.append(fact[:220])
            elif line.startswith("ISSUE:"):
                fact = "Failure pattern: {0}".format(line[6:].strip())
                facts.append(fact[:220])
            elif line.startswith("NEED USER:"):
                fact = "User dependency: {0}".format(line[10:].strip())
                facts.append(fact[:220])
        return facts[:4]

    @staticmethod
    def _trim_step_prefix(text: str) -> str:
        normalized = " ".join(text.strip().split())
        if normalized.lower().startswith("step "):
            parts = normalized.split(":", 1)
            if len(parts) == 2:
                return parts[1].strip()[:260]
        return normalized[:260]

    @staticmethod
    def _archive_priority(record: MemoryRecord) -> float:
        metadata = record.metadata or {}
        salience = float(metadata.get("salience", 0.5))
        access_count = float(metadata.get("access_count", 0))
        return max(0.0, salience + (len(record.text) / 2000.0) - (access_count * 0.08))
