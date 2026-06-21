from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest
from unittest import mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ari_agent.agent import AriAgent
from ari_agent.config import AgentConfig
from ari_agent.support import build_support_bundle, redact_text


class SupportBundleTest(unittest.TestCase):
    def test_redact_text_hides_common_secrets(self) -> None:
        raw = "\n".join(
            [
                "ARI_TELEGRAM_BOT_TOKEN=123456:ABCdefSECRETsecretVALUE",
                "OPENAI_API_KEY=sk_test_secret_value",
                "normal=value",
            ]
        )

        redacted = redact_text(raw)

        self.assertIn("ARI_TELEGRAM_BOT_TOKEN=[REDACTED]", redacted)
        self.assertIn("OPENAI_API_KEY=[REDACTED]", redacted)
        self.assertIn("normal=value", redacted)
        self.assertNotIn("ABCdefSECRETsecretVALUE", redacted)
        self.assertNotIn("sk_test_secret_value", redacted)

    def test_build_support_bundle_creates_redacted_zip(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            config = AgentConfig.from_env(root)
            agent = AriAgent(config)
            agent.initialize()
            env_path = root / "ari.env"
            with mock.patch.object(AgentConfig, "linux_env_path", new_callable=mock.PropertyMock, return_value=env_path):
                env_path.write_text(
                    "\n".join(
                        [
                            "ARI_TELEGRAM_BOT_TOKEN=123456:ABCdefSECRETsecretVALUE",
                            "ARI_TELEGRAM_ADMIN_CHAT_ID=208118",
                            "OPENROUTER_API_KEY=sk_live_should_hide",
                        ]
                    )
                    + "\n",
                    encoding="utf-8",
                )
                config.runtime_config_path.parent.mkdir(parents=True, exist_ok=True)
                config.runtime_config_path.write_text(
                    '{"telegram":{"bot_token":"123456:ABCdefSECRETsecretVALUE"},"custom_secret":"sk_live_should_hide"}\n',
                    encoding="utf-8",
                )
                agent.add_provider(
                    name="ollama",
                    kind="ollama",
                    model_name="gemma3:4b",
                    local=True,
                    reasoning_level="low",
                    api_base="http://127.0.0.1:11434",
                )
                agent.create_job("Inspect workspace", metadata={"source": "telegram", "chat_id": 1})

                bundle_path = build_support_bundle(
                    agent,
                    output_dir=root / "out",
                    journal_reader=lambda service, lines: "log for {0} token=123456:ABCdefSECRETsecretVALUE".format(service),
                    status_reader=lambda services: "status for " + ", ".join(services),
                    journal_lines=40,
                )

            self.assertTrue(bundle_path.exists())
            with zipfile.ZipFile(bundle_path) as archive:
                names = set(archive.namelist())
                self.assertIn("summary.txt", names)
                self.assertIn("doctor.txt", names)
                self.assertIn("first-run.txt", names)
                self.assertIn("provider-doctor.txt", names)
                self.assertIn("jobs.txt", names)
                self.assertIn("recent-events.txt", names)
                self.assertIn("runtime.json", names)
                self.assertIn("ari.env", names)
                self.assertIn("systemd-status.txt", names)
                self.assertIn("ari-telegram.log", names)

                env_text = archive.read("ari.env").decode("utf-8")
                runtime_text = archive.read("runtime.json").decode("utf-8")
                log_text = archive.read("ari-telegram.log").decode("utf-8")
                jobs_text = archive.read("jobs.txt").decode("utf-8")

            self.assertIn("[REDACTED]", env_text)
            self.assertIn("[REDACTED]", runtime_text)
            self.assertIn("[REDACTED]", log_text)
            self.assertIn("Inspect workspace", jobs_text)
            self.assertNotIn("ABCdefSECRETsecretVALUE", env_text + runtime_text + log_text)
            self.assertNotIn("sk_live_should_hide", env_text + runtime_text)


if __name__ == "__main__":
    unittest.main()
