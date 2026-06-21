from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

from .language import WorkingLanguageProfile
from .memory import MemoryStore
from .models import ExecutionEvent, FactRecord, KnowledgeChunk, MemoryRecord, SessionNote, TaskPlan


@dataclass
class ContextSnapshot:
    task: str
    summary: str
    prompt: str
    session_notes: List[SessionNote]
    fact_records: List[FactRecord]
    memories: List[MemoryRecord]
    knowledge_chunks: List[KnowledgeChunk]
    recent_events: List[ExecutionEvent]
    retrieval_path: List[str]


class ContextCompiler:
    def __init__(
        self,
        store: MemoryStore,
        budget_chars: int = 6000,
        language_profile: Optional[WorkingLanguageProfile] = None,
    ) -> None:
        self.store = store
        self.budget_chars = budget_chars
        self.language_profile = language_profile or WorkingLanguageProfile()

    def compile(self, plan: TaskPlan, session_id: Optional[str] = None, knowledge_mode: str = "mix") -> ContextSnapshot:
        internal_task = self.language_profile.prepare_internal_task(plan.task)
        bundle = self.store.recall_hierarchy(
            internal_task,
            session_id=session_id,
            short_limit=5,
            long_limit=5,
            knowledge_limit=4,
            knowledge_mode=knowledge_mode,
        )
        recent_events = self.store.recent_events(limit=8)

        sections: List[str] = []
        sections.append(
            "SYSTEM\n"
            "Work internally in English when possible. "
            "Act incrementally. Prefer short steps and verify before expanding context.\n"
        )
        sections.append("TASK\n{0}\n".format(internal_task))
        sections.append("PLAN\n{0}\n".format(self._format_plan(plan)))

        if bundle.session_notes:
            sections.append("SHORT-TERM MEMORY\n{0}\n".format(self._format_session_notes(bundle.session_notes)))
        if bundle.fact_records:
            sections.append("FACT MEMORY\n{0}\n".format(self._format_facts(bundle.fact_records)))
        if bundle.long_term_memories:
            sections.append("LONG-TERM MEMORY\n{0}\n".format(self._format_memories(bundle.long_term_memories)))
        if bundle.knowledge_chunks:
            sections.append(
                "LARGE KNOWLEDGE MEMORY\n{0}\n".format(self._format_knowledge(bundle.knowledge_chunks))
            )
        if recent_events:
            sections.append("RECENT EXECUTION\n{0}\n".format(self._format_events(recent_events)))
        if bundle.retrieval_path:
            sections.append("RETRIEVAL PATH\n{0}\n".format(" -> ".join(bundle.retrieval_path)))

        prompt = self._fit_budget(sections)
        return ContextSnapshot(
            task=plan.task,
            summary=plan.summary,
            prompt=prompt,
            session_notes=bundle.session_notes,
            fact_records=bundle.fact_records,
            memories=bundle.long_term_memories,
            knowledge_chunks=bundle.knowledge_chunks,
            recent_events=recent_events,
            retrieval_path=bundle.retrieval_path,
        )

    def _fit_budget(self, sections: List[str]) -> str:
        result = ""
        seen = set()
        for section in sections:
            normalized = " ".join(section.split())
            if normalized in seen:
                continue
            seen.add(normalized)
            remaining = self.budget_chars - len(result)
            if remaining <= 0:
                break
            if len(section) <= remaining:
                result += section + "\n"
            else:
                result += section[: max(0, remaining - 4)] + "...\n"
        return result.strip()

    @staticmethod
    def _format_plan(plan: TaskPlan) -> str:
        lines = []
        for index, step in enumerate(plan.steps, start=1):
            line = "{0}. {1} - {2}".format(index, step.title, step.objective)
            if step.command:
                line += " [cmd: {0}]".format(step.command)
            lines.append(line)
        return "\n".join(lines)

    @staticmethod
    def _format_memories(memories: List[MemoryRecord]) -> str:
        return "\n".join(
            "- ({0:.2f}) [{1}] {2}".format(memory.score, memory.kind, memory.text[:220])
            for memory in memories
        )

    @staticmethod
    def _format_facts(facts: List[FactRecord]) -> str:
        return "\n".join(
            "- ({0:.2f}) {1}: {2}".format(fact.score, fact.key[:80], fact.value[:180])
            for fact in facts
        )

    @staticmethod
    def _format_session_notes(notes: List[SessionNote]) -> str:
        return "\n".join(
            "- ({0:.2f}) {1}".format(
                note.score,
                str(note.metadata.get("compact_text", note.text))[:220],
            )
            for note in notes
        )

    @staticmethod
    def _format_knowledge(chunks: List[KnowledgeChunk]) -> str:
        return "\n".join(
            "- ({0:.2f}) [{1}] {2}".format(chunk.score, chunk.title, chunk.text[:220])
            for chunk in chunks
        )

    @staticmethod
    def _format_events(events: List[ExecutionEvent]) -> str:
        return "\n".join(
            "- [{0}] {1}: {2}".format(event.status, event.step_id, event.observation[:220])
            for event in events
        )
