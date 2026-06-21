import json
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ari_agent.agent import AriAgent
from ari_agent.config import AgentConfig
from ari_agent.lightrag import HTTPResponse, LightRAGClient, LightRAGProfile
from ari_agent.memory import MemoryStore
from ari_agent.memory_policy import MemoryPolicy
from ari_agent.models import PlanStep, TaskPlan


class MemoryStoreTest(unittest.TestCase):
    def test_recall_prefers_related_memory(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            store = MemoryStore(Path(tmp_dir) / "agent.db")
            store.initialize()
            store.remember("SQLite stores long-term episodic memory", kind="semantic")
            store.remember("The shell executor runs Linux commands", kind="semantic")

            matches = store.search("Where is long-term memory stored?", limit=1)

            self.assertEqual(len(matches), 1)
            self.assertIn("memory", matches[0].text.lower())

    def test_fact_memory_upserts_and_supersedes_old_value(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            store = MemoryStore(Path(tmp_dir) / "agent.db")
            store.initialize()

            first = store.upsert_fact("favorite drink", "coffee", metadata={"source": "user"})
            second = store.upsert_fact("favorite drink", "green tea", metadata={"source": "user"})
            facts = store.search_facts("favorite drink", limit=3)

            self.assertEqual(second.value, "green tea")
            self.assertEqual(len(facts), 1)
            self.assertEqual(facts[0].value, "green tea")
            self.assertTrue(facts[0].metadata.get("supersedes_fact_id") == first.id)

    def test_recall_hierarchy_uses_fact_memory_before_long_term(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            store = MemoryStore(Path(tmp_dir) / "agent.db")
            store.initialize()
            store.upsert_fact("favorite drink", "green tea", metadata={"source": "user"})
            store.remember_long_term("Favorite drink used to be coffee.", kind="semantic")

            bundle = store.recall_hierarchy("What is the favorite drink?", knowledge_limit=2)

            self.assertTrue(bundle.fact_records)
            self.assertIn("fact-memory", bundle.retrieval_path)
            self.assertEqual(bundle.fact_records[0].value, "green tea")

    def test_temporal_fact_queries_can_recall_previous_value(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            store = MemoryStore(Path(tmp_dir) / "agent.db")
            store.initialize()
            store.upsert_fact("favorite drink", "coffee", metadata={"source": "user"})
            store.upsert_fact("favorite drink", "green tea", metadata={"source": "user"})

            current = store.search_facts("what is the favorite drink now", limit=2)
            past = store.search_facts("what was the favorite drink before", limit=2)

            self.assertTrue(current)
            self.assertEqual(current[0].value, "green tea")
            self.assertTrue(past)
            self.assertEqual(past[0].value, "coffee")

    def test_recall_prefers_semantic_fact_for_pluralized_query(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            store = MemoryStore(Path(tmp_dir) / "agent.db")
            store.initialize()
            store.remember("Hermes-style verification saves tokens", kind="semantic")
            store.remember("Task accepted: build a Linux agent", kind="episodic")

            matches = store.search("How do we save tokens?", limit=1)

            self.assertEqual(len(matches), 1)
            self.assertIn("token", matches[0].text.lower())

    def test_session_promotion_clears_short_term_and_stores_outcome(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            store = MemoryStore(Path(tmp_dir) / "agent.db")
            store.initialize()
            session_id = store.create_session("Design a memory policy")
            store.append_session_note(session_id, "We should keep working memory short.")
            store.append_session_note(session_id, "Resolved result: use promotion after completion.")

            promoted = store.close_session(
                session_id,
                outcome_summary="Short-term memory is cleared after promotion.",
                distilled_facts=["Use long-term memory for distilled facts."],
            )

            self.assertEqual(store.session_note_count(session_id), 0)
            self.assertEqual(len(promoted), 2)
            matches = store.search_long_term("How do we handle resolved sessions?", limit=2)
            self.assertTrue(any("resolved session outcome" in item.text.lower() for item in matches))

    def test_hierarchy_falls_back_to_knowledge_memory(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            store = MemoryStore(Path(tmp_dir) / "agent.db")
            store.initialize()
            store.ingest_document(
                title="LightRAG notes",
                content=(
                    "LightRAG supports incremental indexing, dual-level retrieval, "
                    "and multiple query modes such as local, global, hybrid, and mix."
                ),
                source="research",
            )

            bundle = store.recall_hierarchy("Which query modes does LightRAG use?", knowledge_limit=2)

            self.assertTrue(bundle.knowledge_chunks)
            self.assertIn("lightrag-style", bundle.retrieval_path)

    def test_recall_hierarchy_marks_graph_expansion_in_path(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            store = MemoryStore(Path(tmp_dir) / "agent.db")
            store.initialize()
            store.ingest_document(
                title="Provider guide",
                content=(
                    "Alpha token provider requires loader registration and config wiring. "
                    "Second chunk explains the validation checklist and runtime smoke test. "
                    "Third chunk contains unrelated appendix material."
                ),
                source="guide",
                metadata={"topic": "provider"},
                chunk_chars=70,
                overlap=0,
            )

            bundle = store.recall_hierarchy("loader registration config wiring", knowledge_limit=2)

            self.assertIn("lightrag-style", bundle.retrieval_path)
            self.assertIn("knowledge-graph", bundle.retrieval_path)

    def test_remote_lightrag_query_is_used_when_enabled(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            profile = LightRAGProfile(backend="lightrag", api_base="http://127.0.0.1:9621")

            def fake_transport(http_request):
                if http_request.url.endswith("/query"):
                    payload = {
                        "results": [
                            {
                                "title": "LightRAG server",
                                "content": "Remote LightRAG returned the knowledge context.",
                                "source": "remote",
                                "score": 0.91,
                            }
                        ]
                    }
                    return HTTPResponse(status_code=200, headers={}, body=json.dumps(payload).encode("utf-8"))
                return HTTPResponse(status_code=200, headers={}, body=json.dumps({"track_id": "trk-1"}).encode("utf-8"))

            store = MemoryStore(
                Path(tmp_dir) / "agent.db",
                lightrag_profile=profile,
                lightrag_client=LightRAGClient(profile, transport=fake_transport),
            )
            store.initialize()

            bundle = store.recall_hierarchy("Need remote knowledge", knowledge_limit=2)

            self.assertTrue(bundle.knowledge_chunks)
            self.assertEqual(bundle.retrieval_path, ["lightrag-remote"])
            self.assertEqual(bundle.knowledge_chunks[0].metadata.get("retrieval_backend"), "lightrag")

    def test_archive_long_term_memory_moves_record_to_knowledge_layer(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            store = MemoryStore(Path(tmp_dir) / "agent.db")
            store.initialize()
            record = store.remember_long_term(
                "This is a longer operational note that should be archived into indexed knowledge memory.",
                kind="semantic",
                metadata={"topic": "memory"},
            )

            chunk_count = store.archive_long_term_memory(record.id, title="Archived note")
            updated = store.get_long_term_memory(record.id)
            chunks = store.search_knowledge("operational note indexed knowledge", limit=2)

            self.assertEqual(chunk_count, 1)
            self.assertTrue(updated.metadata.get("archived_to_knowledge"))
            self.assertTrue(chunks)

    def test_knowledge_search_expands_to_adjacent_document_chunk(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            store = MemoryStore(Path(tmp_dir) / "agent.db")
            store.initialize()
            store.ingest_document(
                title="Provider guide",
                content=(
                    "Alpha token provider requires loader registration and config wiring. "
                    "Second chunk explains the validation checklist and runtime smoke test. "
                    "Third chunk contains unrelated appendix material."
                ),
                source="guide",
                metadata={"topic": "provider"},
                chunk_chars=70,
                overlap=0,
            )

            matches = store.search_knowledge("loader registration config wiring", limit=2, mode="mix")

            self.assertEqual(len(matches), 2)
            self.assertTrue(any(chunk.metadata.get("graph_link_reason") for chunk in matches))
            self.assertTrue(
                any(
                    marker in str(chunk.metadata.get("graph_link_reason", ""))
                    for chunk in matches
                    for marker in ("adjacent-chunk", "nearby-chunk", "same-document")
                )
            )

    def test_knowledge_search_expands_to_same_topic_document(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            store = MemoryStore(Path(tmp_dir) / "agent.db")
            store.initialize()
            store.ingest_document(
                title="Provider onboarding",
                content="Loader registration is required for every provider implementation.",
                source="guide",
                metadata={"topic": "provider"},
            )
            store.ingest_document(
                title="Provider testing",
                content="Always run a runtime smoke test after provider registration.",
                source="playbook",
                metadata={"topic": "provider"},
            )
            store.ingest_document(
                title="Memory notes",
                content="This unrelated note is only here to keep the ranked set larger than the output limit.",
                source="notes",
                metadata={"topic": "memory"},
            )

            matches = store.search_knowledge("provider registration", limit=2, mode="mix")

            self.assertEqual(len(matches), 2)
            self.assertTrue(any("same-topic" in str(chunk.metadata.get("graph_link_reason", "")) for chunk in matches))

    def test_policy_distills_verified_notes_and_drops_noise(self) -> None:
        policy = MemoryPolicy()
        notes = [
            type("Note", (), {"id": "1", "text": "Maybe try another plan later.", "metadata": {}, "created_at": 1.0}),
            type(
                "Note",
                (),
                {
                    "id": "2",
                    "text": "Step memory design [verified]: Use long-term memory for distilled facts.",
                    "metadata": {"status": "verified"},
                    "created_at": 2.0,
                },
            ),
        ]

        resolution = policy.resolve_session(notes, outcome_summary="Memory policy resolved.")

        self.assertTrue(resolution.distilled_facts)
        self.assertIn("1", resolution.drop_notes)

    def test_policy_marks_verified_session_as_flush_ready(self) -> None:
        policy = MemoryPolicy()
        notes = [
            type(
                "Note",
                (),
                {
                    "id": "1",
                    "text": "Step retry pacing [verified]: use a safer interval after temporary provider pacing errors.",
                    "metadata": {"status": "verified"},
                    "created_at": 1.0,
                },
            ),
            type(
                "Note",
                (),
                {
                    "id": "2",
                    "text": "TASK: stabilize retries\nSTATUS: completed\nDONE: safer pacing learned\nNEXT: reuse the same interval",
                    "metadata": {"kind": "compact_summary", "language": "en"},
                    "created_at": 2.0,
                },
            ),
        ]

        resolution = policy.resolve_session(notes, outcome_summary="Retry pacing stabilized.")

        self.assertTrue(resolution.flush_ready)
        self.assertGreaterEqual(resolution.maturity_score, policy.FLUSH_READY_THRESHOLD)
        self.assertTrue(resolution.maturity_reasons)

    def test_policy_keeps_exploratory_session_unflushed(self) -> None:
        policy = MemoryPolicy()
        notes = [
            type("Note", (), {"id": "1", "text": "Maybe try another retry policy later.", "metadata": {}, "created_at": 1.0}),
            type("Note", (), {"id": "2", "text": "Investigate whether pacing should be provider-specific.", "metadata": {}, "created_at": 2.0}),
            type("Note", (), {"id": "3", "text": "Question: should we keep all retry logs?", "metadata": {}, "created_at": 3.0}),
            type("Note", (), {"id": "4", "text": "Hypothesis: a shorter summary may help.", "metadata": {}, "created_at": 4.0}),
        ]

        resolution = policy.resolve_session(notes, outcome_summary="")

        self.assertFalse(resolution.flush_ready)
        self.assertLess(resolution.maturity_score, policy.FLUSH_READY_THRESHOLD)

    def test_policy_suggests_archiving_large_long_term_records(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            store = MemoryStore(Path(tmp_dir) / "agent.db")
            store.initialize()
            large_text = "Reference material " * 40
            store.remember_long_term(large_text, kind="semantic", metadata={"topic": "rag"})

            policy = MemoryPolicy()
            records = store.list_long_term_memories()
            density = policy.summarize_topic_density(records)
            for record in records:
                record.metadata["topic_density"] = density.get("rag", 0)
            suggestions = policy.review_long_term(records)

            self.assertTrue(suggestions)
            self.assertEqual(suggestions[0].target_layer, "knowledge")

    def test_agent_can_apply_safe_archive_policy(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            agent = AriAgent(config)
            agent.initialize()
            agent.remember(
                "Reference material " * 40,
                kind="semantic",
            )

            applied = agent.apply_memory_policy(archive_limit=1)

            self.assertTrue(applied)

    def test_agent_memory_apply_can_flush_short_term_session(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            agent = AriAgent(config)
            agent.initialize()
            session_id = agent.start_session("Investigate memory flow")
            agent.store.append_session_note(
                session_id,
                "Step flush [verified]: use long-term memory for distilled facts.",
                metadata={"status": "verified"},
            )
            agent.store.append_session_note(
                session_id,
                "Large reference block " * 30,
                metadata={"pin_to_knowledge": True},
            )

            applied = agent.apply_memory_policy(session_id=session_id, archive_limit=1)

            self.assertTrue(any("flushed session" in item for item in applied))
            self.assertEqual(agent.store.session_note_count(session_id), 0)

    def test_agent_memory_apply_keeps_immature_short_term_session(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            agent = AriAgent(config)
            agent.initialize()
            session_id = agent.start_session("Investigate memory flow")
            agent.store.append_session_note(
                session_id,
                "Maybe try another memory policy later.",
                metadata={"kind": "working_note"},
            )
            agent.store.append_session_note(
                session_id,
                "Question: should all retry notes be archived?",
                metadata={"kind": "working_note"},
            )

            applied = agent.apply_memory_policy(session_id=session_id, archive_limit=1)

            self.assertFalse(any("flushed session" in item for item in applied))
            self.assertGreater(agent.store.session_note_count(session_id), 0)

    def test_close_session_syncs_parseable_facts_into_fact_memory(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            agent = AriAgent(config)
            agent.initialize()
            session_id = agent.start_session("Update preferences")
            agent.store.append_session_note(
                session_id,
                "Step update profile [verified]: favorite drink: green tea",
                metadata={"status": "verified"},
            )

            agent.close_session(session_id, "Profile updated.", facts=["favorite drink: green tea"])
            facts = agent.store.search_facts("favorite drink", limit=2)

            self.assertTrue(facts)
            self.assertEqual(facts[0].key, "favorite drink")
            self.assertEqual(facts[0].value, "green tea")

    def test_agent_remembers_paired_lesson_do_and_avoid(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            agent = AriAgent(config)
            agent.initialize()

            chunk_count = agent.remember_lesson(
                topic="Add token provider",
                do_steps=[
                    "Mirror the existing provider interface and register the provider in the loader.",
                    "Add provider-specific tests before wiring the config.",
                ],
                avoid_steps=[
                    "Do not patch only the config without registering the runtime provider.",
                    "Do not skip the integration test because the first implementation often misses a hook.",
                ],
                summary="Pattern for safely adding a new token provider.",
            )
            matches = agent.recall("Add token provider avoid steps", limit=6)

            self.assertEqual(chunk_count, 1)
            self.assertTrue(any("[long:semantic] Add token provider - DO:" in item for item in matches))
            self.assertTrue(any("[long:semantic] Add token provider - AVOID:" in item for item in matches))

    def test_agent_can_auto_remember_simple_fact_from_user_text(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            agent = AriAgent(config)
            agent.initialize()

            remembered = agent.auto_remember_facts_from_text(
                "My id is 208118",
                source="telegram-user",
                metadata={"chat_id": 1},
            )
            facts = agent.store.search_facts("current id", limit=2)

            self.assertEqual(remembered, 1)
            self.assertTrue(facts)
            self.assertEqual(facts[0].key.lower(), "id")
            self.assertEqual(facts[0].value, "208118")
            self.assertTrue(facts[0].metadata.get("auto_captured"))

    def test_agent_does_not_auto_remember_workflow_instruction_as_fact(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            agent = AriAgent(config)
            agent.initialize()

            remembered = agent.auto_remember_facts_from_text("Step 1 - add provider and then run tests")
            facts = agent.store.search_facts("provider", limit=2)

            self.assertEqual(remembered, 0)
            self.assertEqual(facts, [])

    def test_close_session_builds_lesson_from_failed_and_verified_steps(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            agent = AriAgent(config)
            agent.initialize()
            session_id = agent.start_session("Add token provider")
            agent.store.append_session_note(
                session_id,
                "Step register provider [failed]: execution error: provider missing in loader",
                metadata={"status": "failed"},
            )
            agent.store.append_session_note(
                session_id,
                "Step register provider [verified]: add provider to loader and run integration test",
                metadata={"status": "verified"},
            )

            agent.close_session(session_id, "Provider integration resolved.")
            matches = agent.recall("Add token provider what not to do", limit=8)

            self.assertTrue(any("Add token provider - AVOID:" in item for item in matches))

    def test_agent_can_flush_session_manually(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            agent = AriAgent(config)
            agent.initialize()
            session_id = agent.start_session("Investigate memory flow")
            agent.store.append_session_note(
                session_id,
                "Step flush [verified]: move distilled result into long-term memory and clear short-term notes",
                metadata={"status": "verified"},
            )

            promoted, summary, flushed = agent.flush_session(session_id, "Manual flush completed")

            self.assertTrue(flushed)
            self.assertEqual(summary, "Manual flush completed")
            self.assertGreaterEqual(promoted, 1)
            self.assertEqual(agent.store.session_note_count(session_id), 0)

    def test_agent_flush_session_is_idempotent_when_session_is_empty(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            agent = AriAgent(config)
            agent.initialize()
            session_id = agent.start_session("Investigate memory flow")
            agent.store.clear_session(session_id)

            promoted, summary, flushed = agent.flush_session(session_id, "Nothing to flush")

            self.assertFalse(flushed)
            self.assertEqual(promoted, 0)
            self.assertEqual(summary, "Nothing to flush")

    def test_search_session_prefers_compact_summary_notes(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            store = MemoryStore(Path(tmp_dir) / "agent.db")
            store.initialize()
            session_id = store.create_session("Investigate retries")
            store.append_session_note(
                session_id,
                "This is a very long conversational explanation about retries, pacing, context, user messaging, and many side details that are not all equally useful for future execution.",
                metadata={"kind": "conversation"},
            )
            store.append_session_note(
                session_id,
                "TASK: investigate retries\nSTATUS: completed\nDONE: retry pacing learned\nNEXT: reuse the same interval",
                metadata={"kind": "compact_summary", "language": "en"},
            )

            matches = store.search_session(session_id, "retry pacing interval", limit=1)

            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0].metadata.get("kind"), "compact_summary")

    def test_long_session_note_gets_compact_text_capsule(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            store = MemoryStore(Path(tmp_dir) / "agent.db")
            store.initialize()
            session_id = store.create_session("Investigate retries")

            store.append_session_note(
                session_id,
                "This is a very long conversational explanation about retries, pacing, context, user messaging, "
                "and many side details that are not all equally useful for future execution but should still be "
                "compressed for the active working memory.",
                metadata={"kind": "conversation"},
            )

            note = store.list_session_notes(session_id)[0]

            self.assertIn("compact_text", note.metadata)
            self.assertTrue(str(note.metadata["compact_text"]).startswith("CONTEXT:"))
            self.assertLess(len(str(note.metadata["compact_text"])), len(note.text))

    def test_policy_prefers_compact_text_for_promotion(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            store = MemoryStore(Path(tmp_dir) / "agent.db")
            store.initialize()
            session_id = store.create_session("Stabilize retries")
            store.append_session_note(
                session_id,
                "Step retry pacing [verified]: This is a long explanation about adding a safer retry interval, "
                "keeping the cooldown stable, and avoiding overuse of the provider after temporary pacing errors "
                "so that future runs can continue safely without wasting tokens.",
                metadata={"status": "verified"},
            )

            resolution = MemoryPolicy().resolve_session(store.list_session_notes(session_id), outcome_summary="Done")

            self.assertTrue(resolution.distilled_facts)
            self.assertTrue(any("STEP: retry pacing" in fact for fact in resolution.distilled_facts))
            self.assertFalse(any("This is a long explanation" == fact for fact in resolution.distilled_facts))

    def test_agent_stores_compact_internal_summary_after_run(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            agent = AriAgent(config, sleep_fn=lambda sec: None)
            agent.initialize()
            agent.planner = type(
                "Planner",
                (),
                {
                    "create_plan": lambda self, task: TaskPlan(
                        task=task,
                        summary="Inspect workspace and verify the path",
                        steps=[PlanStep(id="step-1", title="Inspect", objective="Inspect workspace", command="pwd")],
                    )
                },
            )()
            agent._handle_step = lambda task, step, execute: ("stdout: /tmp/workspace | exit=0", "verified")  # type: ignore[method-assign]

            report = agent.run("Inspect workspace", execute=True, resolve=False)
            notes = agent.store.list_session_notes(report.session_id)
            compact_notes = [note for note in notes if note.metadata.get("kind") == "compact_summary"]

            self.assertEqual(len(compact_notes), 1)
            self.assertIn("STATUS: completed", compact_notes[0].text)
            self.assertIn("TASK:", compact_notes[0].text)
            self.assertEqual(compact_notes[0].metadata.get("language"), "en")


if __name__ == "__main__":
    unittest.main()
