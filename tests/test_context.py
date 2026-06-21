from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ari_agent.context import ContextCompiler
from ari_agent.memory import MemoryStore
from ari_agent.models import PlanStep, TaskPlan


class ContextCompilerTest(unittest.TestCase):
    def test_context_respects_budget(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            store = MemoryStore(Path(tmp_dir) / "agent.db")
            store.initialize()
            session_id = store.create_session("Design a token-efficient planner")
            store.append_session_note(session_id, "Keep only the facts needed for this task.")
            for index in range(10):
                store.remember(
                    "Memory entry {0} about token efficiency and planning".format(index),
                    kind="semantic",
                )
            store.ingest_document(
                title="Memory architecture",
                content="Large knowledge memory stores chunked documents for fallback retrieval.",
                source="notes",
            )

            compiler = ContextCompiler(store, budget_chars=500)
            plan = TaskPlan(
                task="Design a token-efficient planner",
                summary="Design a token-efficient planner",
                steps=[PlanStep(id="1", title="Draft", objective="Draft the planner")],
            )

            snapshot = compiler.compile(plan, session_id=session_id)

            self.assertLessEqual(len(snapshot.prompt), 500)
            self.assertTrue(snapshot.session_notes)

    def test_context_prefers_compact_session_capsule_text(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            store = MemoryStore(Path(tmp_dir) / "agent.db")
            store.initialize()
            session_id = store.create_session("Investigate retries")
            store.append_session_note(
                session_id,
                "This is a very long conversational explanation about retries, pacing, context, user messaging, "
                "and many side details that are not all equally useful for future execution but should still be "
                "compressed before entering the active prompt budget.",
                metadata={"kind": "conversation"},
            )

            compiler = ContextCompiler(store, budget_chars=800)
            plan = TaskPlan(
                task="Investigate retries",
                summary="Investigate retries",
                steps=[PlanStep(id="1", title="Inspect", objective="Inspect retry state")],
            )

            snapshot = compiler.compile(plan, session_id=session_id)
            note = store.list_session_notes(session_id)[0]

            self.assertIn(str(note.metadata.get("compact_text")), snapshot.prompt)
            self.assertNotIn(note.text, snapshot.prompt)

    def test_context_includes_fact_memory_when_relevant(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            store = MemoryStore(Path(tmp_dir) / "agent.db")
            store.initialize()
            store.upsert_fact("favorite drink", "green tea", metadata={"source": "user"})

            compiler = ContextCompiler(store, budget_chars=800)
            plan = TaskPlan(
                task="Answer what the favorite drink is",
                summary="Answer what the favorite drink is",
                steps=[PlanStep(id="1", title="Answer", objective="Answer the question")],
            )

            snapshot = compiler.compile(plan)

            self.assertTrue(snapshot.fact_records)
            self.assertIn("FACT MEMORY", snapshot.prompt)
            self.assertIn("favorite drink: green tea", snapshot.prompt)


if __name__ == "__main__":
    unittest.main()
