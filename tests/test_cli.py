import os
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ari_agent.agent import AriAgent
from ari_agent.bootstrap import format_first_run, format_provider_doctor, provider_bootstrap_spec
from ari_agent.cli import _prime_env_from_linux_env_file, _run_setup_wizard, build_parser
from ari_agent.config import AgentConfig
from ari_agent.diagnostics import DoctorAction, DoctorReport
from ari_agent.runtime import RuntimeConfigStore


class CliFormattingTest(unittest.TestCase):
    def test_first_run_format_includes_fix_steps_when_actions_exist(self) -> None:
        report = DoctorReport(
            created_at=1.0,
            checks=[
                type("Check", (), {"label": "telegram_token", "level": "warn"})(),
            ],
            actions=[
                DoctorAction(
                    label="telegram_connect",
                    detail="Connect the Telegram bot.",
                    command="ari telegram-connect <bot-token> --admin-chat-id <chat-id> --auto-execute --background-worker",
                )
            ],
            provider_count=0,
        )

        rendered = format_first_run(report)

        self.assertIn("fix these first:", rendered)
        self.assertIn("local alpha checklist before Telegram:", rendered)
        self.assertIn("ari telegram-connect", rendered)
        self.assertIn("goal: clear the actions above", rendered)

    def test_first_run_format_marks_ready_when_no_actions_exist(self) -> None:
        report = DoctorReport(
            created_at=1.0,
            provider_count=1,
            checks=[type("Check", (), {"label": "telegram_token", "level": "ok"})()],
        )

        rendered = format_first_run(report)

        self.assertIn("runtime looks ready for a live alpha pass.", rendered)
        self.assertIn("telegram alpha checklist:", rendered)
        self.assertIn("goal: if all five checks pass", rendered)

    def test_provider_bootstrap_spec_uses_expected_defaults(self) -> None:
        preset = provider_bootstrap_spec("ollama-local")

        self.assertEqual(preset["kind"], "ollama")
        self.assertEqual(preset["model"], "gemma3:4b")
        self.assertTrue(preset["local"])
        self.assertFalse(preset["paid"])

    def test_provider_bootstrap_spec_supports_gemini_free(self) -> None:
        preset = provider_bootstrap_spec("gemini-free")

        self.assertEqual(preset["kind"], "gemini")
        self.assertEqual(preset["model"], "gemini-3.5-flash")
        self.assertFalse(preset["local"])
        self.assertFalse(preset["paid"])
        self.assertEqual(preset["api_key_env"], "GEMINI_API_KEY")

    def test_provider_doctor_recommends_missing_stack_layers(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            agent = AriAgent(config)
            agent.initialize()

            rendered = format_provider_doctor(config, agent.list_providers())

            self.assertIn("providers total: 0", rendered)
            self.assertIn("ari provider-bootstrap ollama-local", rendered)
            self.assertIn("ari provider-bootstrap gemini-free", rendered)
            self.assertIn("ari provider-bootstrap openrouter-free", rendered)
            self.assertIn("ari provider-bootstrap openai-premium", rendered)

    def test_provider_doctor_reports_balanced_stack_and_missing_env(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            config.planner_backend = "llm"
            agent = AriAgent(config)
            agent.initialize()
            agent.add_provider(
                name="ollama",
                kind="ollama",
                model_name="gemma3:4b",
                local=True,
                paid=False,
                reasoning_level="low",
                quality=0.45,
                speed=0.85,
                cost_tier="cheap",
                rpm_limit=30,
                priority=80,
                api_base="http://127.0.0.1:11434",
            )
            agent.add_provider(
                name="openrouter",
                kind="openrouter",
                model_name="openai/gpt-4o-mini",
                local=False,
                paid=False,
                reasoning_level="medium",
                quality=0.62,
                speed=0.72,
                cost_tier="cheap",
                rpm_limit=12,
                priority=70,
                api_base="https://openrouter.ai/api/v1",
                api_key_env="OPENROUTER_API_KEY",
            )
            agent.add_provider(
                name="openai",
                kind="openai",
                model_name="gpt-5",
                local=False,
                paid=True,
                reasoning_level="high",
                quality=0.95,
                speed=0.60,
                cost_tier="premium",
                priority=60,
                api_base="https://api.openai.com/v1",
                api_key_env="OPENAI_API_KEY",
            )
            agent.set_simple_task_model("ollama", "gemma3:4b")

            rendered = format_provider_doctor(
                config,
                agent.list_providers(),
                overrides=agent.list_task_model_overrides(),
            )

            self.assertIn("coverage: local=1 free=1 paid=1", rendered)
            self.assertIn("LLM planner can route", rendered)
            self.assertIn("export OPENAI_API_KEY=...", rendered)
            self.assertIn("export OPENROUTER_API_KEY=...", rendered)
            self.assertNotIn("ari provider-bootstrap ollama-local", rendered)
            self.assertIn("task-type model overrides:", rendered)
            self.assertIn("simple: ollama/gemma3:4b", rendered)

    def test_cli_parser_supports_provider_primary_command(self) -> None:
        parser = build_parser()

        args = parser.parse_args(["provider-primary", "ollama", "gemma3:4b"])

        self.assertEqual(args.command, "provider-primary")
        self.assertEqual(args.provider, "ollama")
        self.assertEqual(args.model, "gemma3:4b")

    def test_cli_parser_supports_gemini_provider_bootstrap_preset(self) -> None:
        parser = build_parser()

        args = parser.parse_args(["provider-bootstrap", "gemini-free"])

        self.assertEqual(args.command, "provider-bootstrap")
        self.assertEqual(args.preset, "gemini-free")

    def test_cli_parser_supports_provider_primary_clear_command(self) -> None:
        parser = build_parser()

        args = parser.parse_args(["provider-primary-clear"])

        self.assertEqual(args.command, "provider-primary-clear")

    def test_cli_parser_supports_provider_remove_command(self) -> None:
        parser = build_parser()

        args = parser.parse_args(["provider-remove", "openrouter"])

        self.assertEqual(args.command, "provider-remove")
        self.assertEqual(args.provider, "openrouter")

    def test_cli_parser_supports_provider_model_remove_command(self) -> None:
        parser = build_parser()

        args = parser.parse_args(["provider-model-remove", "openrouter", "openai/gpt-4o-mini"])

        self.assertEqual(args.command, "provider-model-remove")
        self.assertEqual(args.provider, "openrouter")
        self.assertEqual(args.model, "openai/gpt-4o-mini")

    def test_cli_parser_supports_provider_enable_disable_commands(self) -> None:
        parser = build_parser()

        enable_args = parser.parse_args(["provider-enable", "ollama"])
        disable_args = parser.parse_args(["provider-disable", "ollama"])

        self.assertEqual(enable_args.command, "provider-enable")
        self.assertEqual(enable_args.provider, "ollama")
        self.assertEqual(disable_args.command, "provider-disable")
        self.assertEqual(disable_args.provider, "ollama")

    def test_cli_parser_supports_status_why_trace_and_jobs_commands(self) -> None:
        parser = build_parser()

        status_args = parser.parse_args(["status", "job-123"])
        why_args = parser.parse_args(["why"])
        trace_args = parser.parse_args(["trace", "job-123", "--limit", "5"])
        jobs_args = parser.parse_args(["jobs", "--limit", "7"])

        self.assertEqual(status_args.command, "status")
        self.assertEqual(status_args.job, "job-123")
        self.assertEqual(why_args.command, "why")
        self.assertIsNone(why_args.job)
        self.assertEqual(trace_args.command, "trace")
        self.assertEqual(trace_args.job, "job-123")
        self.assertEqual(trace_args.limit, 5)
        self.assertEqual(jobs_args.command, "jobs")
        self.assertEqual(jobs_args.limit, 7)

    def test_cli_parser_supports_setup_command(self) -> None:
        parser = build_parser()

        args = parser.parse_args(["setup", "--skip-verify"])

        self.assertEqual(args.command, "setup")
        self.assertTrue(args.skip_verify)

    def test_setup_wizard_can_configure_telegram_and_provider_preset(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            with mock.patch("pathlib.Path.home", return_value=Path(tmp_dir)):
                config = AgentConfig.from_env(Path(tmp_dir))
                agent = AriAgent(config)
                agent.initialize()
                runtime_store = RuntimeConfigStore(config.runtime_config_path)

                inputs = iter(
                    [
                        "1",          # configure Telegram now
                        "208118",     # admin chat id
                        "2",          # add provider preset
                        "1",          # ollama-local
                        "4",          # set primary model
                        "ollama",
                        "gemma3:4b",
                        "5",          # set simple-task model
                        "ollama",
                        "gemma3:4b",
                        "1",          # done
                    ]
                )
                secrets = iter(
                    [
                        "123456:abc-token",  # telegram token
                    ]
                )

                class FakeClient:
                    def __init__(self, settings) -> None:
                        self.settings = settings

                    def get_me(self):
                        return {"username": "aritestbot"}

                summary = _run_setup_wizard(
                    config,
                    agent,
                    runtime_store,
                    input_fn=lambda _prompt="": next(inputs),
                    secret_input_fn=lambda _prompt="": next(secrets),
                    print_fn=lambda _text="": None,
                    verify_telegram=True,
                    client_factory=FakeClient,
                )

                payload = runtime_store.load()
                env_text = config.linux_env_path.read_text(encoding="utf-8")

                self.assertIn("telegram=@aritestbot", summary)
                self.assertEqual(payload["telegram"]["bot_token"], "123456:abc-token")
                self.assertEqual(payload["telegram"]["admin_chat_id"], "208118")
                self.assertTrue(any(provider.name == "ollama" for provider in agent.list_providers()))
                self.assertEqual(agent.list_task_model_overrides()["primary"]["provider_name"], "ollama")
                self.assertEqual(agent.list_task_model_overrides()["simple"]["model_name"], "gemma3:4b")
                self.assertIn("ARI_TELEGRAM_BOT_TOKEN=123456:abc-token", env_text)

    def test_setup_wizard_can_skip_telegram_for_now(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            with mock.patch("pathlib.Path.home", return_value=Path(tmp_dir)):
                config = AgentConfig.from_env(Path(tmp_dir))
                agent = AriAgent(config)
                agent.initialize()
                runtime_store = RuntimeConfigStore(config.runtime_config_path)

                inputs = iter(
                    [
                        "2",  # skip Telegram
                        "1",  # done with providers
                    ]
                )

                summary = _run_setup_wizard(
                    config,
                    agent,
                    runtime_store,
                    input_fn=lambda _prompt="": next(inputs),
                    secret_input_fn=lambda _prompt="": "",
                    print_fn=lambda _text="": None,
                    verify_telegram=False,
                )

                payload = runtime_store.load()

                self.assertEqual(payload.get("telegram"), None)
                self.assertIn("telegram=not-configured", summary)

    def test_prime_env_from_linux_env_file_loads_non_placeholder_values(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            home_dir = Path(tmp_dir)
            env_path = home_dir / ".config" / "ari-agent" / "ari.env"
            env_path.parent.mkdir(parents=True, exist_ok=True)
            env_path.write_text(
                "\n".join(
                    [
                        "ARI_AGENT_DATA_DIR=/tmp/ari-data",
                        "ARI_TELEGRAM_BOT_TOKEN=REPLACE_WITH_BOT_TOKEN",
                        "CUSTOM_VALUE=hello",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            with mock.patch.dict("os.environ", {}, clear=True):
                _prime_env_from_linux_env_file(home_dir)

                self.assertEqual("/tmp/ari-data", os.environ["ARI_AGENT_DATA_DIR"])
                self.assertEqual("hello", os.environ["CUSTOM_VALUE"])
                self.assertNotIn("ARI_TELEGRAM_BOT_TOKEN", os.environ)


if __name__ == "__main__":
    unittest.main()
