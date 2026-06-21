from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ari_agent.config import AgentConfig
from ari_agent.diagnostics import RuntimeDoctor
from ari_agent.memory import MemoryStore
from ari_agent.provider_registry import ProviderRegistry
from ari_agent.provider_routing import ModelProfile, ProviderProfile


class DiagnosticsTest(unittest.TestCase):
    @staticmethod
    def _doctor(
        config,
        store,
        registry,
        *,
        existing_paths=None,
        systemd_status=None,
        linger=True,
        env_values=None,
        binaries=None,
        modules=None,
    ):
        existing = {str(item) for item in (existing_paths or [])}
        statuses = systemd_status or {}
        return RuntimeDoctor(
            config,
            store,
            registry,
            file_exists_fn=lambda path: str(path) in existing,
            systemctl_status_fn=lambda name: statuses.get(name, "missing"),
            systemctl_available_fn=lambda: True,
            linger_enabled_fn=lambda _username: linger,
            env_file_values_fn=lambda _path: dict(env_values or {}),
            binary_exists_fn=lambda name: True if binaries is None else bool(binaries.get(name, False)),
            module_available_fn=lambda name: True if modules is None else bool(modules.get(name, False)),
        )

    def test_doctor_reports_missing_telegram_token(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            store = MemoryStore(config.db_path)
            store.initialize()
            doctor = self._doctor(config, store, ProviderRegistry(config.runtime_store()))

            report = doctor.inspect()

            self.assertTrue(report.ok)
            self.assertEqual(report.summary, "ok with warnings")
            self.assertTrue(any(item.label == "telegram_token" and item.level == "warn" for item in report.checks))
            self.assertTrue(any(action.label == "telegram_connect" for action in report.actions))

    def test_doctor_skips_telegram_service_checks_when_telegram_is_not_configured(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            store = MemoryStore(config.db_path)
            store.initialize()
            doctor = self._doctor(
                config,
                store,
                ProviderRegistry(config.runtime_store()),
                existing_paths=[
                    config.systemd_user_dir / "ari-worker.service",
                    config.systemd_user_dir / "ari-watchdog.service",
                ],
                systemd_status={
                    "ari-worker.service": "active",
                    "ari-watchdog.service": "active",
                },
            )

            report = doctor.inspect()

            self.assertFalse(any(item.label == "ari-telegram.service" for item in report.checks))
            self.assertFalse(any(action.label == "restart_services" and "ari-telegram.service" in action.command for action in report.actions))

    def test_doctor_reports_healthy_resume_split_when_disabled(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            config.telegram_bot_token = "token"
            config.telegram_admin_chat_id = "123"
            config.telegram_auto_execute = True
            config.telegram_inline_execution = False
            config.telegram_resume_jobs = False
            store = MemoryStore(config.db_path)
            store.initialize()
            doctor = self._doctor(config, store, ProviderRegistry(config.runtime_store()))

            report = doctor.inspect()

            self.assertTrue(any(item.label == "resume_jobs" and item.level == "ok" for item in report.checks))
            self.assertTrue(any(item.label == "inline_execution" and item.level == "ok" for item in report.checks))
            self.assertEqual(report.summary, "ok with warnings")

    def test_doctor_reports_clean_ok_when_runtime_is_background_worker_ready(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            config.telegram_bot_token = "token"
            config.telegram_admin_chat_id = "123"
            config.telegram_auto_execute = True
            config.telegram_inline_execution = False
            config.telegram_resume_jobs = False
            store = MemoryStore(config.db_path)
            store.initialize()
            registry = ProviderRegistry(config.runtime_store())
            registry.save_provider(
                ProviderProfile(
                    name="local",
                    kind="ollama",
                    local=True,
                    priority=80,
                    models=[ModelProfile(name="tiny", local=True)],
                )
            )
            existing_paths = [
                config.linux_env_path,
                config.systemd_user_dir / "ari-telegram.service",
                config.systemd_user_dir / "ari-worker.service",
                config.systemd_user_dir / "ari-watchdog.service",
            ]
            doctor = self._doctor(
                config,
                store,
                registry,
                existing_paths=existing_paths,
                systemd_status={
                    "ari-telegram.service": "active",
                    "ari-worker.service": "active",
                    "ari-watchdog.service": "active",
                },
                linger=True,
            )

            report = doctor.inspect()

            self.assertTrue(any(item.label == "execution_mode" and item.level == "ok" for item in report.checks))
            self.assertEqual(report.summary, "ok")
            self.assertEqual(report.actions, [])

    def test_doctor_warns_when_queue_mode_is_set_but_auto_execute_is_disabled(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            config.telegram_bot_token = "token"
            config.telegram_admin_chat_id = "123"
            config.telegram_auto_execute = False
            config.telegram_inline_execution = False
            config.telegram_resume_jobs = False
            store = MemoryStore(config.db_path)
            store.initialize()
            doctor = self._doctor(config, store, ProviderRegistry(config.runtime_store()))

            report = doctor.inspect()

            self.assertTrue(any(item.label == "worker_activation" and item.level == "warn" for item in report.checks))
            self.assertTrue(any(action.label == "background_worker_mode" for action in report.actions))

    def test_doctor_warns_when_queued_jobs_exist_but_nothing_is_running(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            config.telegram_bot_token = "token"
            config.telegram_admin_chat_id = "123"
            config.telegram_auto_execute = True
            config.telegram_inline_execution = False
            config.telegram_resume_jobs = False
            store = MemoryStore(config.db_path)
            store.initialize()
            store.create_session("Queued task")
            store.create_job(task="Queued task", summary="Queued task", session_id=store.create_session("Queued task"), steps=[], metadata={})
            doctor = self._doctor(config, store, ProviderRegistry(config.runtime_store()))

            report = doctor.inspect()

            self.assertTrue(any(item.label == "active_jobs" and item.level == "warn" for item in report.checks))

    def test_doctor_reports_systemd_and_linger_gaps(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            config.telegram_bot_token = "token"
            config.telegram_admin_chat_id = "123"
            config.telegram_auto_execute = True
            config.telegram_inline_execution = False
            config.telegram_resume_jobs = False
            store = MemoryStore(config.db_path)
            store.initialize()
            doctor = self._doctor(
                config,
                store,
                ProviderRegistry(config.runtime_store()),
                existing_paths=[],
                systemd_status={"ari-telegram.service": "missing", "ari-worker.service": "inactive", "ari-watchdog.service": "enabled"},
                linger=False,
            )

            report = doctor.inspect()

            self.assertTrue(any(item.label == "systemd_units" and item.level == "warn" for item in report.checks))
            self.assertTrue(any(item.label == "linger" and item.level == "warn" for item in report.checks))
            self.assertTrue(any(item.label == "ari-worker.service" and item.level == "warn" for item in report.checks))
            self.assertTrue(any(action.label == "install_units" for action in report.actions))
            self.assertTrue(any(action.label == "linger" for action in report.actions))
            self.assertTrue(any(action.label == "restart_services" for action in report.actions))

    def test_doctor_reads_effective_telegram_settings_from_env_file(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            store = MemoryStore(config.db_path)
            store.initialize()
            doctor = self._doctor(
                config,
                store,
                ProviderRegistry(config.runtime_store()),
                env_values={
                    "ARI_TELEGRAM_BOT_TOKEN": "token-from-env-file",
                    "ARI_TELEGRAM_ADMIN_CHAT_ID": "208118",
                    "ARI_TELEGRAM_AUTO_EXECUTE": "true",
                    "ARI_TELEGRAM_INLINE_EXECUTION": "false",
                    "ARI_TELEGRAM_RESUME_JOBS": "false",
                },
            )

            report = doctor.inspect()

            self.assertTrue(any(item.label == "telegram_token" and item.level == "ok" for item in report.checks))
            self.assertTrue(any(item.label == "telegram_admin" and item.level == "ok" for item in report.checks))
            self.assertTrue(any(item.label == "execution_mode" and item.level == "ok" for item in report.checks))
            self.assertTrue(any(item.label == "inline_execution" and item.level == "ok" for item in report.checks))
            self.assertTrue(any(item.label == "resume_jobs" and item.level == "ok" for item in report.checks))

    def test_doctor_warns_when_env_file_data_dir_uses_unexpanded_home_shortcut(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            store = MemoryStore(config.db_path)
            store.initialize()
            doctor = self._doctor(
                config,
                store,
                ProviderRegistry(config.runtime_store()),
                existing_paths=[config.linux_env_path],
                env_values={
                    "ARI_AGENT_DATA_DIR": "%h/.local/share/ari-agent/data",
                    "ARI_TELEGRAM_BOT_TOKEN": "token-from-env-file",
                },
            )

            report = doctor.inspect()

            self.assertTrue(any(item.label == "env_data_dir" and item.level == "warn" for item in report.checks))
            self.assertTrue(any(action.label == "env_data_dir" for action in report.actions))

    def test_doctor_reports_attachment_runtime_gaps(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            store = MemoryStore(config.db_path)
            store.initialize()
            doctor = self._doctor(
                config,
                store,
                ProviderRegistry(config.runtime_store()),
                binaries={"tesseract": False, "pdftoppm": False},
                modules={"pypdf": False, "docx": False},
            )

            report = doctor.inspect()

            self.assertTrue(any(item.label == "pypdf" and item.level == "warn" for item in report.checks))
            self.assertTrue(any(item.label == "python_docx" and item.level == "warn" for item in report.checks))
            self.assertTrue(any(item.label == "tesseract" and item.level == "warn" for item in report.checks))
            self.assertTrue(any(item.label == "pdftoppm" and item.level == "warn" for item in report.checks))
            self.assertTrue(any(action.label == "attachment_runtime" for action in report.actions))

    def test_doctor_reports_attachment_runtime_ready(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            store = MemoryStore(config.db_path)
            store.initialize()
            doctor = self._doctor(
                config,
                store,
                ProviderRegistry(config.runtime_store()),
                binaries={"tesseract": True, "pdftoppm": True},
                modules={"pypdf": True, "docx": True},
            )

            report = doctor.inspect()

            self.assertTrue(any(item.label == "pypdf" and item.level == "ok" for item in report.checks))
            self.assertTrue(any(item.label == "python_docx" and item.level == "ok" for item in report.checks))
            self.assertTrue(any(item.label == "tesseract" and item.level == "ok" for item in report.checks))
            self.assertTrue(any(item.label == "pdftoppm" and item.level == "ok" for item in report.checks))


if __name__ == "__main__":
    unittest.main()
