import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ari_agent.agent import AriAgent
from ari_agent.config import AgentConfig
from ari_agent.llm import HTTPResponse, LLMProviderError, ProviderLLMClient
from ari_agent.planner import HeuristicPlanner, LLMPlanner


class HeuristicPlannerTest(unittest.TestCase):
    def test_extracts_command_from_fragment(self) -> None:
        planner = HeuristicPlanner()

        plan = planner.create_plan("Inspect the workspace cmd: pwd")

        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].command, "pwd")
        self.assertEqual(plan.steps[0].objective, "Inspect the workspace")

    def test_llm_planner_uses_provider_and_parses_json_plan(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            config.planner_backend = "llm"
            agent = AriAgent(config)
            agent.initialize()
            agent.add_provider(
                name="local",
                kind="ollama",
                model_name="gemma3:4b",
                local=True,
                reasoning_level="medium",
                quality=0.7,
                speed=0.8,
                cost_tier="cheap",
                priority=90,
                api_base="http://127.0.0.1:11434",
            )

            def fake_transport(http_request):
                self.assertEqual(http_request.url, "http://127.0.0.1:11434/api/chat")
                payload = json.loads(http_request.body.decode("utf-8"))
                self.assertEqual(payload["model"], "gemma3:4b")
                self.assertFalse(payload["stream"])
                self.assertEqual(payload["format"], "json")
                message = {
                    "summary": "Inspect, patch, verify",
                    "steps": [
                        {
                            "title": "Inspect state",
                            "objective": "Inspect the current workspace state for the task.",
                            "command": "pwd",
                            "verification_hint": "The workspace path is visible.",
                        }
                    ],
                }
                return HTTPResponse(
                    status_code=200,
                    headers={},
                    body=json.dumps({"message": {"content": json.dumps(message)}}).encode("utf-8"),
                )

            agent.llm_client = ProviderLLMClient(transport=fake_transport)
            agent.planner = agent._build_planner()

            plan = agent.planner.create_plan("Inspect the Linux workspace and show the current path")

            self.assertEqual(plan.summary, "Inspect, patch, verify")
            self.assertEqual(len(plan.steps), 1)
            self.assertEqual(plan.steps[0].command, "pwd")

    def test_llm_planner_falls_back_after_provider_error(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            config.planner_backend = "llm"
            agent = AriAgent(config)
            agent.initialize()
            agent.add_provider(
                name="premium",
                kind="openai",
                model_name="gpt-5",
                paid=True,
                reasoning_level="high",
                quality=0.95,
                speed=0.6,
                cost_tier="premium",
                priority=70,
                api_base="https://api.openai.com/v1",
                api_key_env="ARI_TEST_OPENAI_KEY",
            )

            old_key = os.environ.get("ARI_TEST_OPENAI_KEY")
            os.environ["ARI_TEST_OPENAI_KEY"] = "test-key"
            try:
                def failing_transport(_http_request):
                    raise LLMProviderError(
                        message="OPENAI provider error: Too many requests.",
                        status_code=429,
                        retry_after_sec=12.0,
                    )

                agent.llm_client = ProviderLLMClient(transport=failing_transport)
                agent.planner = agent._build_planner()

                plan = agent.planner.create_plan("Inspect the workspace cmd: pwd")
                provider = agent.list_providers()[0]
                model = provider.models[0]

                self.assertEqual(plan.steps[0].command, "pwd")
                self.assertGreaterEqual(model.rate_limit.cooldown_until, model.rate_limit.last_limit_at + 12.0)
                self.assertEqual(model.rate_limit.last_error_category, "rate_limit")
            finally:
                if old_key is None:
                    os.environ.pop("ARI_TEST_OPENAI_KEY", None)
                else:
                    os.environ["ARI_TEST_OPENAI_KEY"] = old_key

    def test_llm_planner_waits_for_router_delay_before_live_request(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            config.planner_backend = "llm"
            agent = AriAgent(config)
            agent.initialize()
            agent.add_provider(
                name="free",
                kind="openrouter",
                model_name="gpt-4o-mini",
                paid=False,
                reasoning_level="medium",
                quality=0.6,
                speed=0.7,
                cost_tier="cheap",
                rpm_limit=60,
                priority=70,
            )
            agent.report_provider_request("free", "gpt-4o-mini")
            provider = agent.list_providers()[0]
            provider.models[0].rate_limit.learned_interval_sec = 4.0
            provider.models[0].rate_limit.last_request_at = 100.0
            agent.provider_registry.save_provider(provider)

            captured = {"slept": [], "requested": False}
            agent.provider_router = agent.provider_router.__class__(now_fn=lambda: 101.0)

            def fake_sleep(seconds):
                captured["slept"].append(seconds)

            def fake_transport(_http_request):
                captured["requested"] = True
                message = {
                    "summary": "Use routed planner",
                    "steps": [
                        {
                            "title": "Inspect state",
                            "objective": "Inspect current state.",
                            "command": "",
                            "verification_hint": "State is visible.",
                        }
                    ],
                }
                return HTTPResponse(
                    status_code=200,
                    headers={},
                    body=json.dumps(
                        {"choices": [{"message": {"content": json.dumps(message)}}]}
                    ).encode("utf-8"),
                )

            agent.llm_client = ProviderLLMClient(transport=fake_transport)
            agent.planner = LLMPlanner(
                provider_registry=agent.provider_registry,
                provider_router=agent.provider_router,
                task_classifier=agent.task_classifier,
                language_profile=agent.language,
                llm_client=agent.llm_client,
                fallback=agent.heuristic_planner,
                report_request=agent.report_provider_request,
                report_success=agent.report_provider_success,
                report_error=agent.report_provider_error,
                sleep_fn=fake_sleep,
            )

            plan = agent.planner.create_plan("Add a new provider and update the related tests")

            self.assertEqual(plan.summary, "Use routed planner")
            self.assertTrue(captured["requested"])
            self.assertEqual(len(captured["slept"]), 1)
            self.assertGreaterEqual(captured["slept"][0], 3.0)

    def test_llm_planner_falls_back_instead_of_blocking_on_long_delay(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            config.planner_backend = "llm"
            agent = AriAgent(config)
            agent.initialize()
            agent.add_provider(
                name="free",
                kind="openrouter",
                model_name="gpt-4o-mini",
                paid=False,
                reasoning_level="medium",
                quality=0.6,
                speed=0.7,
                cost_tier="cheap",
                rpm_limit=60,
                priority=70,
            )
            provider = agent.list_providers()[0]
            provider.models[0].rate_limit.learned_interval_sec = 45.0
            provider.models[0].rate_limit.last_request_at = 100.0
            agent.provider_registry.save_provider(provider)
            agent.provider_router = agent.provider_router.__class__(now_fn=lambda: 101.0)

            captured = {"slept": [], "requested": False}

            def fake_sleep(seconds):
                captured["slept"].append(seconds)

            def fake_transport(_http_request):
                captured["requested"] = True
                return HTTPResponse(status_code=200, headers={}, body=b"{}")

            agent.llm_client = ProviderLLMClient(transport=fake_transport)
            agent.planner = LLMPlanner(
                provider_registry=agent.provider_registry,
                provider_router=agent.provider_router,
                task_classifier=agent.task_classifier,
                language_profile=agent.language,
                llm_client=agent.llm_client,
                fallback=agent.heuristic_planner,
                report_request=agent.report_provider_request,
                report_success=agent.report_provider_success,
                report_error=agent.report_provider_error,
                sleep_fn=fake_sleep,
            )

            plan = agent.planner.create_plan("Inspect the workspace cmd: pwd")

            self.assertEqual(plan.steps[0].command, "pwd")
            self.assertFalse(captured["requested"])
            self.assertEqual(captured["slept"], [])

    def test_agent_uses_heuristic_planner_by_default(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            agent = AriAgent(config)

            self.assertIsInstance(agent.planner, HeuristicPlanner)

    def test_agent_can_enable_llm_planner(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            config.planner_backend = "auto"
            agent = AriAgent(config)

            self.assertIsInstance(agent.planner, LLMPlanner)


if __name__ == "__main__":
    unittest.main()
