from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ari_agent.models import TaskPlan
from ari_agent.agent import RunReport
from ari_agent.attachments import AttachmentExtraction
from ari_agent.diagnostics import DoctorCheck
from ari_agent.diagnostics import RuntimeDoctor
from ari_agent.progress import ProgressEvent, ProgressState
from ari_agent.telegram import TelegramAgentService, TelegramProgressReporter


class FakeTelegramClient:
    def __init__(self) -> None:
        self.reactions = []
        self.messages = []
        self.edits = []
        self.actions = []
        self.documents = []
        self.callback_answers = []
        self.files = {}
        self.file_bytes = {}

    def set_message_reaction(self, chat_id, message_id, emoji):
        self.reactions.append((chat_id, message_id, emoji))
        return True

    def send_message(self, chat_id, text, reply_to_message_id=None, disable_notification=True, reply_markup=None):
        self.messages.append((chat_id, text, reply_to_message_id, disable_notification, reply_markup))
        return {"message_id": 777}

    def edit_message_text(self, chat_id, message_id, text, reply_markup=None):
        self.edits.append((chat_id, message_id, text, reply_markup))
        return True

    def send_chat_action(self, chat_id, action="typing"):
        self.actions.append((chat_id, action))
        return True

    def send_document(self, chat_id, file_path, caption="", reply_to_message_id=None, disable_notification=True):
        self.documents.append((chat_id, str(file_path), caption, reply_to_message_id, disable_notification))
        return {"message_id": 778}

    def answer_callback_query(self, callback_query_id, text=""):
        self.callback_answers.append((callback_query_id, text))
        return True

    def get_file(self, file_id):
        return self.files[file_id]

    def download_file_bytes(self, file_path):
        return self.file_bytes[file_path]


class FakeAgent:
    def __init__(self) -> None:
        self.run_calls = []
        self.latest = None
        self.created_jobs = []
        self.auto_facts = []
        self.manual_facts = []
        self.providers = []
        self.task_overrides = {}
        self.ingested_documents = []

    def remember_this(self, text, title="Manual memory", source="manual"):
        self.remembered = (text, title, source)
        return 1

    def remember_fact(self, key, value, source="manual", metadata=None):
        self.manual_facts.append({"key": key, "value": value, "source": source, "metadata": metadata or {}})
        return None

    def remember_lesson(self, topic, do_steps, avoid_steps, summary="", source="manual-lesson"):
        self.lesson = {
            "topic": topic,
            "do_steps": do_steps,
            "avoid_steps": avoid_steps,
            "summary": summary,
            "source": source,
        }
        return 1

    def ingest_document(self, title, content, source=""):
        self.ingested_documents.append({"title": title, "content": content, "source": source})
        return 3

    def auto_remember_facts_from_text(self, text, source="user-message", metadata=None):
        self.auto_facts.append({"text": text, "source": source, "metadata": metadata or {}})
        return 1

    def add_provider(
        self,
        name,
        kind,
        model_name,
        local=False,
        paid=False,
        reasoning_level="medium",
        quality=0.5,
        speed=0.5,
        cost_tier="cheap",
        rpm_limit=0,
        tpm_limit=0,
        min_interval_sec=0.0,
        priority=50,
        api_base="",
        api_key_env="",
    ):
        model = type(
            "Model",
            (),
            {
                "name": model_name,
                "reasoning_level": reasoning_level,
                "cost_tier": cost_tier,
                "local": local,
                "paid": paid,
            },
        )()
        provider = type(
            "Provider",
            (),
            {
                "name": name,
                "kind": kind,
                "local": local,
                "paid": paid,
                "priority": priority,
                "api_base": api_base,
                "api_key_env": api_key_env,
                "enabled": True,
                "models": [model],
            },
        )()
        self.providers = [item for item in self.providers if item.name != name]
        self.providers.append(provider)

    def list_providers(self):
        return list(self.providers)

    def set_simple_task_model(self, provider_name, model_name):
        self.task_overrides["simple"] = {"provider_name": provider_name, "model_name": model_name}

    def clear_simple_task_model(self):
        self.task_overrides.pop("simple", None)

    def set_primary_model(self, provider_name, model_name):
        self.task_overrides["primary"] = {"provider_name": provider_name, "model_name": model_name}

    def clear_primary_model(self):
        self.task_overrides.pop("primary", None)

    def remove_provider(self, provider_name):
        before = len(self.providers)
        self.providers = [item for item in self.providers if item.name != provider_name]
        self.task_overrides = {
            key: value
            for key, value in self.task_overrides.items()
            if value.get("provider_name") != provider_name
        }
        return len(self.providers) != before

    def remove_provider_model(self, provider_name, model_name):
        changed = False
        updated = []
        for provider in self.providers:
            if provider.name != provider_name:
                updated.append(provider)
                continue
            remaining_models = [item for item in provider.models if item.name != model_name]
            if len(remaining_models) != len(provider.models):
                changed = True
            if not remaining_models:
                continue
            provider.models = remaining_models
            updated.append(provider)
        self.providers = updated
        self.task_overrides = {
            key: value
            for key, value in self.task_overrides.items()
            if not (value.get("provider_name") == provider_name and value.get("model_name") == model_name)
        }
        return changed

    def set_provider_enabled(self, provider_name, enabled):
        for provider in self.providers:
            if provider.name == provider_name:
                provider.enabled = bool(enabled)
                return True
        return False

    def list_task_model_overrides(self):
        return dict(self.task_overrides)

    def review_memory_policy(self, session_id=None):
        self.reviewed_session_id = session_id
        return []

    def apply_memory_policy(self, session_id=None, archive_limit=3):
        self.applied_session_id = session_id
        self.archive_limit = archive_limit
        return []

    def flush_session(self, session_id, outcome_summary=""):
        self.flushed = {"session_id": session_id, "outcome_summary": outcome_summary}
        return 2, (outcome_summary or "queued summary"), True

    def recent_task_events(self, task, limit=8):
        self.trace_task = task
        self.trace_limit = limit
        return [
            type("Event", (), {"status": "failed", "step_id": "step-a", "observation": "temporary provider error"})(),
            type("Event", (), {"status": "retrying", "step_id": "step-a", "observation": "retry scheduled in 5s"})(),
        ]

    def list_jobs(self, source="", chat_id=0, limit=10):
        self.listed_source = source
        self.listed_chat_id = chat_id
        self.listed_limit = limit
        return [
            type(
                "Job",
                (),
                {
                    "id": "job-1",
                    "task": "Investigate provider",
                    "summary": "Investigate provider",
                    "status": "running",
                    "session_id": "sess-1",
                    "need_user_reason": "",
                    "metadata": {},
                },
            )(),
            type(
                "Job",
                (),
                {
                    "id": "job-2",
                    "task": "Check docs",
                    "summary": "Check docs",
                    "status": "queued",
                    "session_id": "sess-2",
                    "need_user_reason": "",
                    "metadata": {},
                },
            )(),
        ]

    def find_job(self, job_ref, source="", chat_id=0):
        self.find_job_ref = job_ref
        self.find_job_source = source
        self.find_job_chat_id = chat_id
        if job_ref == "job-2":
            return type(
                "Job",
                (),
                {
                    "id": "job-2",
                    "task": "Check docs",
                    "summary": "Check docs",
                    "status": "queued",
                    "session_id": "sess-2",
                    "need_user_reason": "",
                    "metadata": {},
                },
            )()
        return None

    config = type(
        "Config",
        (),
        {
            "telegram_bot_token": "token",
            "telegram_admin_chat_id": "1",
            "telegram_auto_execute": False,
            "telegram_inline_execution": True,
            "telegram_resume_jobs": True,
            "planner_backend": "heuristic",
        },
    )()
    store = type("Store", (), {})()
    provider_registry = type("Providers", (), {})()

    def resume_due_jobs(self, limit=3, execute=False):
        return []

    def latest_job(self, source="", chat_id=0):
        return self.latest

    def pause_job(self, job_id):
        self.latest.status = "paused"
        return self.latest

    def resume_job(self, job_id):
        self.latest.status = "queued"
        return self.latest

    def stop_job(self, job_id):
        self.latest.status = "stopped"
        return self.latest

    def job_status_snapshot(self, job):
        return {
            "job_id": job.id,
            "task": job.task,
            "summary": job.summary,
            "status": job.status,
            "current_step_title": "Configure provider",
            "progress_phase": "terminal",
            "progress_detail": "Configure provider: running shell command",
            "progress_updated_at": 1.0,
            "attempt_count": 2,
            "retry_count": 1,
            "rethink_count": 1,
            "heartbeat_age_sec": 12.0,
            "stale_after_sec": 180,
            "liveness": "alive",
            "next_retry_in_sec": 0.0,
            "need_user_reason": job.need_user_reason,
            "blocker": job.metadata.get("blocker"),
        }

    def create_job(self, task, session_id=None, metadata=None):
        job = type("Job", (), {"id": "job-queued", "task": task, "summary": "queued summary", "status": "queued", "need_user_reason": "", "metadata": metadata or {}})()
        self.created_jobs.append({"task": task, "session_id": session_id, "metadata": metadata})
        return job

    def run(self, task, execute=False, resolve=False, progress_emitter=None, job_metadata=None):
        self.run_calls.append(
            {
                "task": task,
                "execute": execute,
                "resolve": resolve,
                "progress_emitter": progress_emitter,
                "job_metadata": job_metadata,
            }
        )
        return RunReport(
            session_id="sess-1",
            plan=TaskPlan(task=task, summary=task, steps=[]),
            context=type("Ctx", (), {"retrieval_path": []})(),
            events=[],
            upgrades=[],
            promoted_memories=0,
        )


class FakeAttachmentExtractor:
    def __init__(self, kind="image", text="Extracted OCR text") -> None:
        self.kind = kind
        self.text = text
        self.calls = []

    def supported_kind(self, file_name, mime_type="", is_photo=False):
        self.calls.append(("supported", file_name, mime_type, is_photo))
        return self.kind

    def extract(self, file_name, mime_type, content, is_photo=False):
        self.calls.append(("extract", file_name, mime_type, is_photo, bytes(content)))
        return AttachmentExtraction(text=self.text, kind=self.kind)


class ProgressStateTest(unittest.TestCase):
    def test_progress_state_keeps_icon_trail(self) -> None:
        state = ProgressState(language="ru")
        state.advance(ProgressEvent("read"))
        state.advance(ProgressEvent("memory", "ищу контекст"))
        state.advance(ProgressEvent("terminal", "запускаю команду"))

        rendered = state.render()

        self.assertIn("👀", rendered)
        self.assertIn("🧠", rendered)
        self.assertIn("🛠", rendered)

    def test_telegram_progress_reporter_uses_single_status_message(self) -> None:
        client = FakeTelegramClient()
        reporter = TelegramProgressReporter(
            client=client,
            chat_id=1,
            user_message_id=2,
            language="ru",
            status_message_enabled=True,
        )

        reporter.begin()
        reporter.update(ProgressEvent("memory", "ищу память"))
        reporter.finish()

        self.assertEqual(client.reactions[0][2], "👀")
        self.assertEqual(client.reactions[1][2], "⏳")
        self.assertEqual(client.reactions[-1][2], "✅")
        self.assertEqual(len(client.messages), 1)
        self.assertGreaterEqual(len(client.edits), 2)

    def test_telegram_progress_reporter_marks_need_user(self) -> None:
        client = FakeTelegramClient()
        reporter = TelegramProgressReporter(
            client=client,
            chat_id=1,
            user_message_id=2,
            language="ru",
            status_message_enabled=True,
        )

        reporter.begin()
        reporter.need_user("нужна помощь пользователя")

        self.assertEqual(client.reactions[-1][2], "❓")
        self.assertIn("нужен пользователь", client.edits[-1][2])

    def test_telegram_progress_reporter_can_reuse_existing_status_message(self) -> None:
        client = FakeTelegramClient()
        reporter = TelegramProgressReporter(
            client=client,
            chat_id=1,
            user_message_id=2,
            language="ru",
            status_message_enabled=True,
            status_message_id=99,
        )

        reporter.begin()
        reporter.update(ProgressEvent("terminal", "запускаю шаг"))
        reporter.finish()

        self.assertEqual(len(client.messages), 0)
        self.assertGreaterEqual(len(client.edits), 2)
        self.assertEqual(client.edits[0][1], 99)

    def test_telegram_service_supports_memory_pin_directive(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "запомни это: важная деталь интеграции", "ru")

        self.assertTrue(handled)
        self.assertEqual(agent.remembered[0], "важная деталь интеграции")
        self.assertEqual(len(client.messages), 1)

    def test_telegram_service_supports_fact_pin_directive(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "запомни факт: user id: 208118", "ru")

        self.assertTrue(handled)
        self.assertEqual(agent.manual_facts[0]["key"], "user id")
        self.assertEqual(agent.manual_facts[0]["value"], "208118")
        self.assertEqual(agent.manual_facts[0]["source"], "telegram-fact")
        self.assertIn("fact memory", client.messages[0][1])

    def test_telegram_service_supports_lesson_directive(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(
            1,
            2,
            "запомни урок:\nДобавление провайдера\nправильно:\n- зарегистрировать провайдер в loader\nне делать:\n- менять только конфиг\nитог: шаблон для нового провайдера",
            "ru",
        )

        self.assertTrue(handled)
        self.assertEqual(agent.lesson["topic"], "Добавление провайдера")
        self.assertIn("регистрировать провайдер в loader", agent.lesson["do_steps"][0])

    def test_telegram_service_can_flush_short_memory_to_long_term(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.latest = type(
            "Job",
            (),
            {
                "id": "job-memory",
                "task": "Investigate memory",
                "summary": "Investigate memory",
                "session_id": "sess-9",
                "status": "done",
                "need_user_reason": "",
                "metadata": {},
            },
        )()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "очисти короткую память: итог по памяти готов", "ru")

        self.assertTrue(handled)
        self.assertEqual(agent.flushed["session_id"], "sess-9")
        self.assertEqual(agent.flushed["outcome_summary"], "итог по памяти готов")
        self.assertIn("Короткая память очищена", client.messages[0][1])

    def test_telegram_service_reviews_memory_for_latest_chat_session(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.latest = type(
            "Job",
            (),
            {
                "id": "job-review",
                "task": "Investigate memory",
                "summary": "Investigate memory",
                "session_id": "sess-review",
                "status": "running",
                "need_user_reason": "",
                "metadata": {},
            },
        )()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "/memory_review", "ru")

        self.assertTrue(handled)
        self.assertEqual(agent.reviewed_session_id, "sess-review")

    def test_telegram_service_applies_memory_policy_for_latest_chat_session(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.latest = type(
            "Job",
            (),
            {
                "id": "job-apply",
                "task": "Investigate memory",
                "summary": "Investigate memory",
                "session_id": "sess-apply",
                "status": "running",
                "need_user_reason": "",
                "metadata": {},
            },
        )()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "/memory_apply", "ru")

        self.assertTrue(handled)
        self.assertEqual(agent.applied_session_id, "sess-apply")
        self.assertEqual(agent.archive_limit, 3)

    def test_telegram_service_reviews_memory_from_human_phrase(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.latest = type(
            "Job",
            (),
            {
                "id": "job-review-human",
                "task": "Investigate memory",
                "summary": "Investigate memory",
                "session_id": "sess-review-human",
                "status": "running",
                "need_user_reason": "",
                "metadata": {},
            },
        )()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "проверь память", "ru")

        self.assertTrue(handled)
        self.assertEqual(agent.reviewed_session_id, "sess-review-human")

    def test_telegram_service_applies_memory_from_human_phrase(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.latest = type(
            "Job",
            (),
            {
                "id": "job-apply-human",
                "task": "Investigate memory",
                "summary": "Investigate memory",
                "session_id": "sess-apply-human",
                "status": "running",
                "need_user_reason": "",
                "metadata": {},
            },
        )()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "примени память", "ru")

        self.assertTrue(handled)
        self.assertEqual(agent.applied_session_id, "sess-apply-human")

    def test_telegram_service_can_show_memory_menu(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.latest = type(
            "Job",
            (),
            {
                "id": "job-memory-menu",
                "task": "Investigate memory",
                "summary": "Investigate memory",
                "session_id": "sess-memory-menu",
                "status": "running",
                "need_user_reason": "",
                "metadata": {},
            },
        )()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "покажи память", "ru")

        self.assertTrue(handled)
        self.assertIn("Память:", client.messages[0][1])
        self.assertIn("sess-memory-menu", client.messages[0][1])
        self.assertIsNotNone(client.messages[0][4])

    def test_telegram_service_can_show_memory_menu_with_short_alias(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.latest = type(
            "Job",
            (),
            {
                "id": "job-memory-alias",
                "task": "Investigate memory",
                "summary": "Investigate memory",
                "session_id": "sess-memory-alias",
                "status": "running",
                "need_user_reason": "",
                "metadata": {},
            },
        )()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "память", "ru")

        self.assertTrue(handled)
        self.assertIn("Память:", client.messages[0][1])
        self.assertIn("sess-memory-alias", client.messages[0][1])

    def test_telegram_service_replies_to_greeting_without_progress(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        service = TelegramAgentService(agent, client)

        service._handle_update(
            {
                "update_id": 1,
                "message": {
                    "message_id": 10,
                    "text": "привет",
                    "chat": {"id": 1},
                    "from": {"language_code": "ru"},
                },
            }
        )

        self.assertEqual(len(agent.run_calls), 0)
        self.assertEqual(len(client.reactions), 0)
        self.assertEqual(len(client.messages), 1)
        self.assertIn("Привет", client.messages[0][1])

    def test_telegram_service_replies_to_human_status_question(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.latest = type(
            "Job",
            (),
            {"id": "job-human-status", "task": "Inspect project", "summary": "Inspect project", "status": "running", "need_user_reason": "", "metadata": {}},
        )()
        service = TelegramAgentService(agent, client)

        service._handle_update(
            {
                "update_id": 4,
                "message": {
                    "message_id": 13,
                    "text": "что ты сейчас делаешь",
                    "chat": {"id": 1},
                    "from": {"language_code": "ru"},
                },
            }
        )

        self.assertEqual(len(agent.run_calls), 0)
        self.assertEqual(len(client.reactions), 0)
        self.assertEqual(len(client.messages), 1)
        self.assertIn("Статус задачи", client.messages[0][1])

    def test_telegram_service_replies_to_human_status_question_with_punctuation(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.latest = type(
            "Job",
            (),
            {"id": "job-human-status-2", "task": "Inspect project", "summary": "Inspect project", "status": "running", "need_user_reason": "", "metadata": {}},
        )()
        service = TelegramAgentService(agent, client)

        service._handle_update(
            {
                "update_id": 41,
                "message": {
                    "message_id": 19,
                    "text": "что происходит?",
                    "chat": {"id": 1},
                    "from": {"language_code": "ru"},
                },
            }
        )

        self.assertEqual(len(agent.run_calls), 0)
        self.assertEqual(len(client.messages), 1)
        self.assertIn("Статус задачи", client.messages[0][1])

    def test_telegram_service_replies_to_human_queue_question(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        service = TelegramAgentService(agent, client)

        service._handle_update(
            {
                "update_id": 5,
                "message": {
                    "message_id": 14,
                    "text": "покажи очередь",
                    "chat": {"id": 1},
                    "from": {"language_code": "ru"},
                },
            }
        )

        self.assertEqual(len(agent.run_calls), 0)
        self.assertEqual(len(client.messages), 1)
        self.assertIn("Последние задачи", client.messages[0][1])

    def test_telegram_service_replies_to_human_trace_question(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.latest = type(
            "Job",
            (),
            {"id": "job-human-trace", "task": "Investigate provider", "summary": "Investigate provider", "status": "running", "need_user_reason": "", "metadata": {}},
        )()
        service = TelegramAgentService(agent, client)

        service._handle_update(
            {
                "update_id": 6,
                "message": {
                    "message_id": 15,
                    "text": "покажи последние шаги",
                    "chat": {"id": 1},
                    "from": {"language_code": "ru"},
                },
            }
        )

        self.assertEqual(len(agent.run_calls), 0)
        self.assertEqual(len(client.messages), 1)
        self.assertIn("Последние события задачи", client.messages[0][1])

    def test_telegram_service_supports_human_pause_directive(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.latest = type(
            "Job",
            (),
            {"id": "job-pause-human", "task": "Inspect project", "summary": "Inspect project", "status": "running", "need_user_reason": "", "metadata": {}},
        )()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "пауза", "ru")

        self.assertTrue(handled)
        self.assertEqual(agent.latest.status, "paused")
        self.assertIn("Пауза поставлена", client.messages[0][1])

    def test_telegram_service_supports_wait_phrase_as_pause(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.latest = type(
            "Job",
            (),
            {"id": "job-wait-human", "task": "Inspect project", "summary": "Inspect project", "status": "running", "need_user_reason": "", "metadata": {}},
        )()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "подожди", "ru")

        self.assertTrue(handled)
        self.assertEqual(agent.latest.status, "paused")

    def test_telegram_service_supports_stop_phrase(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.latest = type(
            "Job",
            (),
            {"id": "job-stop-human", "task": "Inspect project", "summary": "Inspect project", "status": "running", "need_user_reason": "", "metadata": {}},
        )()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "не надо", "ru")

        self.assertTrue(handled)
        self.assertEqual(agent.latest.status, "stopped")
        self.assertIn("Остановка поставлена", client.messages[0][1])

    def test_telegram_service_continue_phrase_resumes_blocked_job(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.latest = type(
            "Job",
            (),
            {"id": "job-continue-human", "task": "Inspect project", "summary": "Inspect project", "status": "need_user", "need_user_reason": "missing data", "metadata": {}},
        )()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "дальше", "ru")

        self.assertTrue(handled)
        self.assertEqual(agent.latest.status, "queued")
        self.assertIn("снова в очереди", client.messages[0][1].lower())

    def test_telegram_service_continue_phrase_reports_status_when_job_is_alive(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.latest = type(
            "Job",
            (),
            {"id": "job-continue-alive", "task": "Inspect project", "summary": "Inspect project", "status": "running", "need_user_reason": "", "metadata": {}},
        )()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "давай", "ru")

        self.assertTrue(handled)
        self.assertEqual(agent.latest.status, "running")
        self.assertIn("Продолжаю текущую задачу", client.messages[0][1])

    def test_telegram_service_supports_human_provider_simple_override(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.add_provider(
            name="ollama",
            kind="ollama",
            model_name="gemma3:4b",
            local=True,
            paid=False,
            reasoning_level="low",
            cost_tier="cheap",
            api_base="http://127.0.0.1:11434",
        )
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "для простых задач используй ollama gemma3:4b", "ru")

        self.assertTrue(handled)
        self.assertEqual(agent.task_overrides["simple"]["provider_name"], "ollama")
        self.assertEqual(agent.task_overrides["simple"]["model_name"], "gemma3:4b")

    def test_telegram_service_supports_human_provider_simple_clear(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.task_overrides["simple"] = {"provider_name": "ollama", "model_name": "gemma3:4b"}
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "сбрось модель простых задач", "ru")

        self.assertTrue(handled)
        self.assertEqual(agent.task_overrides, {})

    def test_telegram_service_supports_human_provider_onboarding_phrase(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "давай добавим нового провайдера", "ru")

        self.assertTrue(handled)
        self.assertEqual(len(agent.run_calls), 0)
        self.assertIn("ollama gemma3:4b local", client.messages[0][1])

    def test_telegram_service_can_complete_provider_onboarding_from_next_line(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        service = TelegramAgentService(agent, client)

        self.assertTrue(service._handle_directive(1, 2, "давай добавим нового провайдера", "ru"))
        self.assertTrue(service._handle_directive(1, 3, "ollama gemma3:4b local http://127.0.0.1:11434", "ru"))

        self.assertEqual(len(agent.providers), 1)
        self.assertEqual(agent.providers[0].name, "ollama")
        self.assertEqual(agent.providers[0].models[0].name, "gemma3:4b")
        self.assertIn("Провайдер сохранён", client.messages[-1][1])

    def test_telegram_service_can_show_provider_inventory(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.add_provider(name="ollama", kind="ollama", model_name="gemma3:4b", local=True)
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "покажи провайдеров", "ru")

        self.assertTrue(handled)
        self.assertIn("Провайдеры:", client.messages[0][1])
        self.assertIn("ollama", client.messages[0][1])
        self.assertIsNotNone(client.messages[0][4])

    def test_telegram_service_provider_inventory_callback_opens_provider_detail(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.add_provider(name="ollama", kind="ollama", model_name="gemma3:4b", local=True)
        service = TelegramAgentService(agent, client)

        service._handle_update(
            {
                "update_id": 500,
                "callback_query": {
                    "id": "cb-1",
                    "data": "pm:show:ollama",
                    "from": {"language_code": "ru"},
                    "message": {"message_id": 77, "chat": {"id": 1}},
                },
            }
        )

        self.assertEqual(client.edits[0][1], 77)
        self.assertIn("Провайдер: ollama", client.edits[0][2])
        self.assertEqual(client.callback_answers[0][0], "cb-1")

    def test_telegram_service_memory_callback_can_review_memory(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.latest = type(
            "Job",
            (),
            {
                "id": "job-memory-review",
                "task": "Investigate memory",
                "summary": "Investigate memory",
                "session_id": "sess-memory-review",
                "status": "running",
                "need_user_reason": "",
                "metadata": {},
            },
        )()
        service = TelegramAgentService(agent, client)

        service._handle_update(
            {
                "update_id": 5001,
                "callback_query": {
                    "id": "cb-mm-1",
                    "data": "mm:review",
                    "from": {"language_code": "ru"},
                    "message": {"message_id": 177, "chat": {"id": 1}},
                },
            }
        )

        self.assertEqual(agent.reviewed_session_id, "sess-memory-review")
        self.assertIn("Память:", client.edits[0][2])
        self.assertEqual(client.callback_answers[0][0], "cb-mm-1")

    def test_telegram_service_memory_callback_can_apply_memory(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.latest = type(
            "Job",
            (),
            {
                "id": "job-memory-apply",
                "task": "Investigate memory",
                "summary": "Investigate memory",
                "session_id": "sess-memory-apply",
                "status": "running",
                "need_user_reason": "",
                "metadata": {},
            },
        )()
        service = TelegramAgentService(agent, client)

        service._handle_update(
            {
                "update_id": 5002,
                "callback_query": {
                    "id": "cb-mm-2",
                    "data": "mm:apply",
                    "from": {"language_code": "ru"},
                    "message": {"message_id": 178, "chat": {"id": 1}},
                },
            }
        )

        self.assertEqual(agent.applied_session_id, "sess-memory-apply")
        self.assertIn("Последнее действие", client.edits[0][2])

    def test_telegram_service_memory_callback_can_flush_memory(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.latest = type(
            "Job",
            (),
            {
                "id": "job-memory-flush",
                "task": "Investigate memory",
                "summary": "Investigate memory",
                "session_id": "sess-memory-flush",
                "status": "running",
                "need_user_reason": "",
                "metadata": {},
            },
        )()
        service = TelegramAgentService(agent, client)

        service._handle_update(
            {
                "update_id": 5003,
                "callback_query": {
                    "id": "cb-mm-3",
                    "data": "mm:flush",
                    "from": {"language_code": "ru"},
                    "message": {"message_id": 179, "chat": {"id": 1}},
                },
            }
        )

        self.assertEqual(agent.flushed["session_id"], "sess-memory-flush")
        self.assertIn("short -> long", client.edits[0][2])

    def test_telegram_service_provider_callback_can_set_primary_model(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.add_provider(name="ollama", kind="ollama", model_name="gemma3:4b", local=True)
        service = TelegramAgentService(agent, client)

        service._handle_update(
            {
                "update_id": 501,
                "callback_query": {
                    "id": "cb-2",
                    "data": "pm:setp:ollama:0",
                    "from": {"language_code": "ru"},
                    "message": {"message_id": 78, "chat": {"id": 1}},
                },
            }
        )

        self.assertEqual(agent.task_overrides["primary"]["provider_name"], "ollama")
        self.assertEqual(agent.task_overrides["primary"]["model_name"], "gemma3:4b")
        self.assertIn("[primary]", client.edits[0][2])

    def test_telegram_service_provider_callback_can_toggle_provider(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.add_provider(name="openrouter", kind="openrouter", model_name="openai/gpt-4o-mini", paid=False)
        service = TelegramAgentService(agent, client)

        service._handle_update(
            {
                "update_id": 502,
                "callback_query": {
                    "id": "cb-3",
                    "data": "pm:toggle:openrouter",
                    "from": {"language_code": "ru"},
                    "message": {"message_id": 79, "chat": {"id": 1}},
                },
            }
        )

        self.assertFalse(agent.providers[0].enabled)
        self.assertIn("Состояние: off", client.edits[0][2])

    def test_telegram_service_provider_callback_can_delete_provider(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.add_provider(name="openrouter", kind="openrouter", model_name="openai/gpt-4o-mini", paid=False)
        service = TelegramAgentService(agent, client)

        service._handle_update(
            {
                "update_id": 503,
                "callback_query": {
                    "id": "cb-4",
                    "data": "pm:delprov:openrouter",
                    "from": {"language_code": "ru"},
                    "message": {"message_id": 80, "chat": {"id": 1}},
                },
            }
        )

        self.assertEqual(len(agent.providers), 0)
        self.assertIn("Провайдеров пока нет", client.edits[0][2])

    def test_telegram_service_can_disable_provider(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.add_provider(name="ollama", kind="ollama", model_name="gemma3:4b", local=True)
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "выключи провайдера ollama", "ru")

        self.assertTrue(handled)
        self.assertFalse(agent.providers[0].enabled)
        self.assertIn("выключен", client.messages[0][1])

    def test_telegram_service_can_enable_provider(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.add_provider(name="ollama", kind="ollama", model_name="gemma3:4b", local=True)
        agent.providers[0].enabled = False
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "включи провайдера ollama", "ru")

        self.assertTrue(handled)
        self.assertTrue(agent.providers[0].enabled)
        self.assertIn("включён", client.messages[0][1])

    def test_telegram_service_can_delete_provider(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.add_provider(name="ollama", kind="ollama", model_name="gemma3:4b", local=True)
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "удали провайдера ollama", "ru")

        self.assertTrue(handled)
        self.assertEqual(len(agent.providers), 0)
        self.assertIn("Провайдер удалён", client.messages[0][1])

    def test_telegram_service_can_delete_model_from_provider(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.add_provider(name="openai", kind="openai", model_name="gpt-5", paid=True)
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "удали модель gpt-5 из провайдера openai", "ru")

        self.assertTrue(handled)
        self.assertEqual(len(agent.providers), 0)
        self.assertIn("Модель удалена", client.messages[0][1])

    def test_telegram_service_supports_human_simple_model_switch_by_model_name(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.add_provider(
            name="ollama",
            kind="ollama",
            model_name="gemma3:4b",
            local=True,
            paid=False,
            reasoning_level="low",
            cost_tier="cheap",
            api_base="http://127.0.0.1:11434",
        )
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "смени модель на gemma3:4b", "ru")

        self.assertTrue(handled)
        self.assertEqual(agent.task_overrides["primary"]["provider_name"], "ollama")
        self.assertEqual(agent.task_overrides["primary"]["model_name"], "gemma3:4b")
        self.assertIn("Основную модель", client.messages[0][1])

    def test_telegram_service_supports_human_simple_model_switch_by_provider_and_model(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.add_provider(
            name="ollama",
            kind="ollama",
            model_name="gemma3:4b",
            local=True,
            paid=False,
            reasoning_level="low",
            cost_tier="cheap",
            api_base="http://127.0.0.1:11434",
        )
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "смени модель на ollama gemma3:4b", "ru")

        self.assertTrue(handled)
        self.assertEqual(agent.task_overrides["primary"]["provider_name"], "ollama")
        self.assertEqual(agent.task_overrides["primary"]["model_name"], "gemma3:4b")

    def test_telegram_service_uses_progress_only_for_workflow_tasks(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        service = TelegramAgentService(agent, client)

        service._handle_update(
            {
                "update_id": 2,
                "message": {
                    "message_id": 11,
                    "text": "исследуй проект памяти и найди слабые места",
                    "chat": {"id": 1},
                    "from": {"language_code": "ru"},
                },
            }
        )

        self.assertEqual(len(agent.run_calls), 1)
        self.assertFalse(agent.run_calls[0]["resolve"])
        self.assertGreaterEqual(len(client.reactions), 2)
        self.assertGreaterEqual(len(client.messages), 2)
        self.assertEqual(agent.auto_facts[0]["source"], "telegram-user")

    def test_telegram_service_auto_captures_facts_from_plain_message(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        service = TelegramAgentService(agent, client)

        service._handle_update(
            {
                "update_id": 21,
                "message": {
                    "message_id": 31,
                    "text": "my id is 208118",
                    "chat": {"id": 1},
                    "from": {"language_code": "en"},
                },
            }
        )

        self.assertEqual(len(agent.auto_facts), 1)
        self.assertEqual(agent.auto_facts[0]["metadata"]["message_id"], 31)
        self.assertEqual(agent.run_calls[0]["task"], "my id is 208118")

    def test_telegram_service_can_queue_background_job_without_inline_execution(self) -> None:
        client = FakeTelegramClient()
        client.settings = type(
            "Settings",
            (),
            {"admin_chat_id": "", "status_message": True, "auto_execute": True, "inline_execution": False},
        )
        agent = FakeAgent()
        service = TelegramAgentService(agent, client)

        service._handle_update(
            {
                "update_id": 3,
                "message": {
                    "message_id": 12,
                    "text": "исследуй проект и найди слабые места",
                    "chat": {"id": 1},
                    "from": {"language_code": "ru"},
                },
            }
        )

        self.assertEqual(len(agent.created_jobs), 1)
        self.assertEqual(len(agent.run_calls), 0)
        self.assertEqual(agent.created_jobs[0]["metadata"]["status_message_id"], 777)
        self.assertEqual(len(client.messages), 1)
        self.assertFalse(any("поставил в очередь" in message[1].lower() for message in client.messages))

    def test_telegram_service_can_send_digest(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "1", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        service = TelegramAgentService(agent, client)

        service.send_digest(1, "Короткий итог по памяти", title="Memory")

        self.assertEqual(len(client.messages), 1)
        self.assertIn("Memory", client.messages[0][1])
        self.assertIn("Короткий итог по памяти", client.messages[0][1])

    def test_telegram_service_can_send_file(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "1", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        service = TelegramAgentService(agent, client)

        with TemporaryDirectory() as tmp_dir:
            file_path = Path(tmp_dir) / "note.txt"
            file_path.write_text("important", encoding="utf-8")
            service.send_file(1, file_path, caption="Docs")

        self.assertEqual(len(client.documents), 1)
        self.assertIn("note.txt", client.documents[0][1])
        self.assertEqual(client.documents[0][2], "Docs")

    def test_telegram_service_status_command_reports_latest_job(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.latest = type(
            "Job",
            (),
            {"id": "job-1", "task": "Inspect project", "summary": "Inspect project", "status": "running", "need_user_reason": "", "metadata": {}},
        )()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "/status", "ru")

        self.assertTrue(handled)
        self.assertEqual(len(client.messages), 1)
        self.assertIn("Статус задачи", client.messages[0][1])
        self.assertIn("Фаза", client.messages[0][1])
        self.assertIn("Деталь", client.messages[0][1])
        self.assertIn("Активность", client.messages[0][1])
        self.assertEqual(agent.latest.status, "running")

    def test_telegram_service_why_command_reports_structured_blocker(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        blocker = type(
            "Blocker",
            (),
            {
                "category": "missing_access",
                "missing": "API key is missing.",
                "why_needed": "The provider call cannot be made safely.",
                "blocked_step": "Configure provider",
                "what_to_send": "Send the API key.",
                "resume_hint": "After that the task resumes.",
            },
        )()
        agent.latest = type(
            "Job",
            (),
            {
                "id": "job-2",
                "task": "Add provider",
                "summary": "Add provider",
                "status": "need_user",
                "need_user_reason": "missing access",
                "metadata": {"blocker": blocker},
            },
        )()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "/why", "ru")

        self.assertTrue(handled)
        self.assertIn("Что не хватает", client.messages[0][1])

    def test_telegram_service_replies_to_human_why_variation(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        blocker = type(
            "Blocker",
            (),
            {
                "category": "missing_access",
                "missing": "API key is missing.",
                "why_needed": "The provider call cannot be made safely.",
                "blocked_step": "Configure provider",
                "what_to_send": "Send the API key.",
                "resume_hint": "After that the task resumes.",
            },
        )()
        agent.latest = type(
            "Job",
            (),
            {
                "id": "job-why-human",
                "task": "Add provider",
                "summary": "Add provider",
                "status": "need_user",
                "need_user_reason": "missing access",
                "metadata": {"blocker": blocker},
            },
        )()
        service = TelegramAgentService(agent, client)

        service._handle_update(
            {
                "update_id": 42,
                "message": {
                    "message_id": 20,
                    "text": "в чём затык",
                    "chat": {"id": 1},
                    "from": {"language_code": "ru"},
                },
            }
        )

        self.assertEqual(len(agent.run_calls), 0)
        self.assertEqual(len(client.messages), 1)
        self.assertIn("Что не хватает", client.messages[0][1])

    def test_telegram_service_pause_command_acknowledges_safe_boundary(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.latest = type(
            "Job",
            (),
            {"id": "job-3", "task": "Long task", "summary": "Long task", "status": "running", "need_user_reason": "", "metadata": {}},
        )()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "/pause", "ru")

        self.assertTrue(handled)
        self.assertIn("попробует остановить", client.messages[0][1])

    def test_telegram_service_doctor_command_reports_runtime_summary(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        service = TelegramAgentService(agent, client)
        original = RuntimeDoctor.inspect

        def fake_inspect(self):
            return type(
                "DoctorReport",
                (),
                {
                    "summary": "ok with warnings",
                    "active_jobs": 1,
                    "queued_jobs": 2,
                    "blocked_jobs": 0,
                    "paused_jobs": 0,
                    "done_jobs": 4,
                    "provider_count": 3,
                    "checks": [DoctorCheck("warn", "inline_execution", "Inline mode is enabled.")],
                    "actions": [
                        type(
                            "DoctorAction",
                            (),
                            {
                                "label": "background_worker_mode",
                                "detail": "Switch Telegram to background-worker mode.",
                                "command": "ari telegram-connect <bot-token> --admin-chat-id <chat-id> --auto-execute --background-worker",
                            },
                        )()
                    ],
                },
            )()

        RuntimeDoctor.inspect = fake_inspect
        try:
            handled = service._handle_directive(1, 2, "/doctor", "ru")
        finally:
            RuntimeDoctor.inspect = original

        self.assertTrue(handled)
        self.assertIn("Состояние Ari", client.messages[0][1])
        self.assertIn("inline_execution", client.messages[0][1])
        self.assertIn("Что сделать сейчас", client.messages[0][1])

    def test_telegram_service_trace_command_reports_recent_task_events(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.latest = type(
            "Job",
            (),
            {"id": "job-trace", "task": "Investigate provider", "summary": "Investigate provider", "status": "running", "need_user_reason": "", "metadata": {}},
        )()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "/trace", "ru")

        self.assertTrue(handled)
        self.assertEqual(agent.trace_task, "Investigate provider")
        self.assertEqual(agent.trace_limit, 6)
        self.assertIn("Последние события задачи", client.messages[0][1])
        self.assertIn("temporary provider error", client.messages[0][1])

    def test_telegram_service_first_run_command_reports_checklist(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        service = TelegramAgentService(agent, client)
        original = RuntimeDoctor.inspect

        def fake_inspect(self):
            return type(
                "DoctorReport",
                (),
                {
                    "summary": "ok with warnings",
                    "active_jobs": 0,
                    "queued_jobs": 0,
                    "blocked_jobs": 0,
                    "paused_jobs": 0,
                    "done_jobs": 0,
                    "provider_count": 0,
                    "actions": [
                        type("DoctorAction", (), {"detail": "Connect Telegram.", "command": "ari telegram-connect ..."})()
                    ],
                },
            )()

        RuntimeDoctor.inspect = fake_inspect
        try:
            handled = service._handle_directive(1, 2, "/first_run", "ru")
        finally:
            RuntimeDoctor.inspect = original

        self.assertTrue(handled)
        self.assertIn("Итог первого запуска Ari", client.messages[0][1])
        self.assertIn("локальный alpha-чеклист до Telegram", client.messages[0][1])

    def test_telegram_service_ingests_text_document_into_knowledge_memory(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False, "poll_timeout_sec": 25})
        client.files["file-1"] = {"file_path": "docs/note.md"}
        client.file_bytes["docs/note.md"] = b"# Memory plan\nKeep it compact.\n"
        agent = FakeAgent()
        service = TelegramAgentService(agent, client)

        service._handle_update(
            {
                "update_id": 1,
                "message": {
                    "message_id": 2,
                    "chat": {"id": 1},
                    "from": {"language_code": "ru"},
                    "caption": "Память Ari",
                    "document": {
                        "file_id": "file-1",
                        "file_name": "note.md",
                        "mime_type": "text/markdown",
                        "file_size": 120,
                    },
                },
            }
        )

        self.assertEqual(len(agent.ingested_documents), 1)
        self.assertEqual(agent.ingested_documents[0]["title"], "Память Ari")
        self.assertIn("Keep it compact.", agent.ingested_documents[0]["content"])
        self.assertIn("knowledge memory", client.messages[0][1])

    def test_telegram_service_rejects_binary_document_for_ingest(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False, "poll_timeout_sec": 25})
        agent = FakeAgent()
        service = TelegramAgentService(agent, client)

        service._handle_update(
            {
                "update_id": 1,
                "message": {
                    "message_id": 2,
                    "chat": {"id": 1},
                    "from": {"language_code": "ru"},
                    "document": {
                        "file_id": "file-2",
                        "file_name": "archive.zip",
                        "mime_type": "application/zip",
                        "file_size": 1024,
                    },
                },
            }
        )

        self.assertEqual(agent.ingested_documents, [])
        self.assertIn("не поддержан", client.messages[0][1].lower())

    def test_telegram_service_ingests_photo_with_ocr_extractor(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False, "poll_timeout_sec": 25})
        client.files["photo-1"] = {"file_path": "photos/screen.jpg"}
        client.file_bytes["photos/screen.jpg"] = b"fake-jpg"
        agent = FakeAgent()
        extractor = FakeAttachmentExtractor(kind="image", text="Terminal error: missing token")
        service = TelegramAgentService(agent, client, attachment_extractor=extractor)

        service._handle_update(
            {
                "update_id": 2,
                "message": {
                    "message_id": 3,
                    "chat": {"id": 1},
                    "from": {"language_code": "ru"},
                    "caption": "Скриншот ошибки",
                    "photo": [
                        {"file_id": "photo-small", "file_size": 1200},
                        {"file_id": "photo-1", "file_size": 4200},
                    ],
                },
            }
        )

        self.assertEqual(len(agent.ingested_documents), 1)
        self.assertEqual(agent.ingested_documents[0]["title"], "Скриншот ошибки")
        self.assertIn("missing token", agent.ingested_documents[0]["content"])
        self.assertIn("Превью", client.messages[0][1])
        self.assertEqual(extractor.calls[0][0], "supported")
        self.assertEqual(extractor.calls[1][0], "extract")

    def test_telegram_service_ingests_pdf_with_attachment_extractor(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False, "poll_timeout_sec": 25})
        client.files["pdf-1"] = {"file_path": "docs/report.pdf"}
        client.file_bytes["docs/report.pdf"] = b"%PDF-fake"
        agent = FakeAgent()
        extractor = FakeAttachmentExtractor(kind="pdf", text="Report body text")
        service = TelegramAgentService(agent, client, attachment_extractor=extractor)

        service._handle_update(
            {
                "update_id": 3,
                "message": {
                    "message_id": 4,
                    "chat": {"id": 1},
                    "from": {"language_code": "en"},
                    "caption": "Quarterly report",
                    "document": {
                        "file_id": "pdf-1",
                        "file_name": "report.pdf",
                        "mime_type": "application/pdf",
                        "file_size": 4096,
                    },
                },
            }
        )

        self.assertEqual(len(agent.ingested_documents), 1)
        self.assertEqual(agent.ingested_documents[0]["title"], "Quarterly report")
        self.assertIn("Report body text", agent.ingested_documents[0]["content"])
        self.assertIn("Type: pdf", client.messages[0][1])

    def test_telegram_service_provider_doctor_command_reports_stack(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.add_provider(
            name="ollama",
            kind="ollama",
            model_name="gemma3:4b",
            local=True,
            paid=False,
            reasoning_level="low",
            cost_tier="cheap",
            api_base="http://127.0.0.1:11434",
        )
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "/provider_doctor", "ru")

        self.assertTrue(handled)
        self.assertIn("диагностика провайдеров", client.messages[0][1])
        self.assertIn("провайдеров всего: 1", client.messages[0][1])

    def test_telegram_service_provider_bootstrap_command_adds_preset(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "/provider_bootstrap ollama-local", "ru")

        self.assertTrue(handled)
        self.assertEqual(len(agent.providers), 1)
        self.assertEqual(agent.providers[0].name, "ollama")
        self.assertIn("/provider_doctor", client.messages[0][1])

    def test_telegram_service_provider_bootstrap_command_supports_gemini_free(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "/provider_bootstrap gemini-free", "en")

        self.assertTrue(handled)
        self.assertEqual(len(agent.providers), 1)
        self.assertEqual(agent.providers[0].name, "gemini")
        self.assertIn("gemini-3.5-flash", client.messages[0][1])

    def test_telegram_service_provider_simple_command_sets_override(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.add_provider(
            name="ollama",
            kind="ollama",
            model_name="gemma3:4b",
            local=True,
            paid=False,
            reasoning_level="low",
            cost_tier="cheap",
            api_base="http://127.0.0.1:11434",
        )
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "/provider_simple ollama gemma3:4b", "ru")

        self.assertTrue(handled)
        self.assertEqual(agent.task_overrides["simple"]["provider_name"], "ollama")
        self.assertEqual(agent.task_overrides["simple"]["model_name"], "gemma3:4b")
        self.assertIn("Для простых задач", client.messages[0][1])

    def test_telegram_service_provider_simple_clear_command_clears_override(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        agent.task_overrides["simple"] = {"provider_name": "ollama", "model_name": "gemma3:4b"}
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "/provider_simple_clear", "ru")

        self.assertTrue(handled)
        self.assertEqual(agent.task_overrides, {})
        self.assertIn("очищена", client.messages[0][1])

    def test_telegram_service_jobs_command_reports_recent_jobs(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "/jobs", "ru")

        self.assertTrue(handled)
        self.assertEqual(agent.listed_source, "telegram")
        self.assertEqual(agent.listed_chat_id, 1)
        self.assertEqual(agent.listed_limit, 6)
        self.assertIn("Последние задачи", client.messages[0][1])
        self.assertIn("Investigate provider", client.messages[0][1])

    def test_telegram_service_can_target_specific_job_by_argument(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "", "status_message": True, "auto_execute": False})
        agent = FakeAgent()
        service = TelegramAgentService(agent, client)

        handled = service._handle_directive(1, 2, "/status job-2", "ru")

        self.assertTrue(handled)
        self.assertEqual(agent.find_job_ref, "job-2")
        self.assertEqual(agent.find_job_source, "telegram")
        self.assertEqual(agent.find_job_chat_id, 1)
        self.assertIn("Статус задачи", client.messages[0][1])

    def test_telegram_service_notify_job_report_updates_existing_status_message(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "1", "status_message": True, "auto_execute": True})
        agent = FakeAgent()
        service = TelegramAgentService(agent, client)
        job = type(
            "Job",
            (),
            {
                "id": "job-5",
                "task": "Long task",
                "summary": "Long task",
                "status": "running",
                "need_user_reason": "",
                "metadata": {"chat_id": 1, "user_message_id": 2, "status_message_id": 99, "language": "ru"},
            },
        )()
        reporter = service.progress_reporter_for_job(job)
        self.assertIsNotNone(reporter)
        reporter.begin()
        report = RunReport(
            session_id="sess-1",
            plan=TaskPlan(task="Long task", summary="Long task", steps=[]),
            context=type("Ctx", (), {"retrieval_path": []})(),
            events=[type("Event", (), {"status": "verified", "observation": "провайдер добавлен"})()],
            upgrades=[],
            promoted_memories=0,
            final_status="completed",
        )

        service.notify_job_report(job, report, resumed=False, reporter=reporter)

        self.assertEqual(client.reactions[-1][2], "✅")
        self.assertTrue(any("готово" in edit[2].lower() for edit in client.edits))
        self.assertEqual(len(client.messages), 1)

    def test_telegram_service_does_not_resume_jobs_when_auto_execute_is_disabled(self) -> None:
        client = FakeTelegramClient()
        client.settings = type("Settings", (), {"admin_chat_id": "1", "status_message": True, "auto_execute": False})

        class ResumeAgent(FakeAgent):
            def resume_due_jobs(self, limit=3, execute=False):
                raise AssertionError("resume_due_jobs should not be called when auto_execute is disabled")

        service = TelegramAgentService(ResumeAgent(), client)

        service._resume_due_jobs()

    def test_telegram_service_does_not_resume_jobs_when_resume_jobs_is_disabled(self) -> None:
        client = FakeTelegramClient()
        client.settings = type(
            "Settings",
            (),
            {"admin_chat_id": "1", "status_message": True, "auto_execute": True, "resume_jobs": False},
        )

        class ResumeAgent(FakeAgent):
            def resume_due_jobs(self, limit=3, execute=False):
                raise AssertionError("resume_due_jobs should not be called when resume_jobs is disabled")

        service = TelegramAgentService(ResumeAgent(), client)

        service._resume_due_jobs()


if __name__ == "__main__":
    unittest.main()
