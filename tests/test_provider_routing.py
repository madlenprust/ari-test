from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ari_agent.agent import AriAgent
from ari_agent.config import AgentConfig
from ari_agent.provider_errors import ProviderErrorClassifier, ProviderErrorSignal
from ari_agent.provider_routing import AdaptiveThrottle, ModelProfile, ProviderProfile, ProviderRouter, TaskClassifier


class ProviderRoutingTest(unittest.TestCase):
    def test_classifier_marks_operator_task_as_low_reasoning(self) -> None:
        classifier = TaskClassifier()

        profile = classifier.classify("Run pwd and show the output")

        self.assertEqual(profile.reasoning_effort, "low")
        self.assertTrue(profile.operator_like)
        self.assertEqual(profile.complexity, "simple")

    def test_classifier_marks_architecture_task_as_high_reasoning(self) -> None:
        classifier = TaskClassifier()

        profile = classifier.classify("Design the provider architecture and compare tradeoffs for production rollout")

        self.assertEqual(profile.reasoning_effort, "high")
        self.assertTrue(profile.requires_deep_reasoning)
        self.assertEqual(profile.complexity, "deep")

    def test_classifier_marks_regular_implementation_task_as_medium_reasoning(self) -> None:
        classifier = TaskClassifier()

        profile = classifier.classify("Add a new provider and update the related tests")

        self.assertEqual(profile.reasoning_effort, "medium")
        self.assertFalse(profile.operator_like)
        self.assertEqual(profile.complexity, "medium")

    def test_router_prefers_local_cheap_model_for_simple_task(self) -> None:
        classifier = TaskClassifier()
        router = ProviderRouter(now_fn=lambda: 1000.0)
        task = classifier.classify("List the workspace files")
        providers = [
            ProviderProfile(
                name="ollama",
                kind="ollama",
                local=True,
                paid=False,
                priority=70,
                models=[
                    ModelProfile(
                        name="gemma3:4b",
                        reasoning_level="low",
                        local=True,
                        paid=False,
                        quality=0.4,
                        speed=0.8,
                        cost_tier="cheap",
                    )
                ],
            ),
            ProviderProfile(
                name="premium",
                kind="openai",
                local=False,
                paid=True,
                priority=50,
                models=[
                    ModelProfile(
                        name="gpt-5",
                        reasoning_level="high",
                        local=False,
                        paid=True,
                        quality=0.95,
                        speed=0.6,
                        cost_tier="premium",
                    )
                ],
            ),
        ]

        decision = router.choose(providers, task)

        self.assertIsNotNone(decision)
        self.assertEqual(decision.provider_name, "ollama")

    def test_router_prefers_paid_high_reasoning_for_deep_task(self) -> None:
        classifier = TaskClassifier()
        router = ProviderRouter(now_fn=lambda: 1000.0)
        task = classifier.classify("Design a production architecture migration with deep analysis and security review")
        providers = [
            ProviderProfile(
                name="free",
                kind="openrouter",
                paid=False,
                priority=60,
                models=[ModelProfile(name="gpt-4o-mini", reasoning_level="medium", quality=0.6, speed=0.7)],
            ),
            ProviderProfile(
                name="paid",
                kind="openai",
                paid=True,
                priority=60,
                models=[ModelProfile(name="gpt-5", reasoning_level="high", paid=True, quality=0.95, speed=0.6)],
            ),
        ]

        decision = router.choose(providers, task)

        self.assertIsNotNone(decision)
        self.assertEqual(decision.provider_name, "paid")

    def test_router_honors_simple_task_override(self) -> None:
        classifier = TaskClassifier()
        router = ProviderRouter(now_fn=lambda: 1000.0)
        task = classifier.classify("List the workspace files")
        providers = [
            ProviderProfile(
                name="cheap",
                kind="ollama",
                local=True,
                paid=False,
                priority=80,
                models=[ModelProfile(name="gemma3:4b", reasoning_level="low", local=True, paid=False, quality=0.45, speed=0.85, cost_tier="cheap")],
            ),
            ProviderProfile(
                name="premium",
                kind="openai",
                local=False,
                paid=True,
                priority=60,
                models=[ModelProfile(name="gpt-5", reasoning_level="high", local=False, paid=True, quality=0.95, speed=0.6, cost_tier="premium")],
            ),
        ]

        decision = router.choose_with_override(providers, task, preferred_provider_model=("premium", "gpt-5"))

        self.assertIsNotNone(decision)
        self.assertEqual(decision.provider_name, "premium")
        self.assertIn("simple-task override", decision.reason)

    def test_adaptive_throttle_learns_after_semantic_rate_limit(self) -> None:
        model = ModelProfile(name="free-model")
        throttle = AdaptiveThrottle()

        throttle.on_request(model, now=100.0)
        throttle.on_limit_hit(model, retry_after_sec=12.0, now=101.0, error_category="rate_limit")

        self.assertGreaterEqual(model.rate_limit.cooldown_until, 113.0)
        self.assertGreaterEqual(model.rate_limit.learned_interval_sec, 12.0)

    def test_classifier_detects_rate_limit_without_429(self) -> None:
        classifier = ProviderErrorClassifier()

        result = classifier.classify(
            ProviderErrorSignal(
                message="Too many requests for this model. Please retry after 15 seconds.",
                status_code=400,
                provider_name="free",
                provider_kind="openrouter",
                model_name="gpt-4o-mini",
            )
        )

        self.assertEqual(result.category, "rate_limit")
        self.assertTrue(result.should_learn_interval)

    def test_classifier_distinguishes_quota_and_context_failures(self) -> None:
        classifier = ProviderErrorClassifier()

        quota = classifier.classify(
            ProviderErrorSignal(
                message="You exceeded your current quota, please check your billing details.",
                error_code="insufficient_quota",
                provider_name="premium",
            )
        )
        context = classifier.classify(
            ProviderErrorSignal(
                message="This model's maximum context length is 128000 tokens.",
                status_code=400,
                provider_name="premium",
            )
        )

        self.assertEqual(quota.category, "quota_exhausted")
        self.assertFalse(quota.should_learn_interval)
        self.assertEqual(context.category, "context_limit")
        self.assertFalse(context.should_learn_interval)

    def test_agent_persists_provider_and_routing_decision(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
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
            )
            agent.add_provider(
                name="premium",
                kind="openai",
                model_name="gpt-5",
                local=False,
                paid=True,
                reasoning_level="high",
                quality=0.95,
                speed=0.6,
                cost_tier="premium",
                priority=60,
            )

            decision = agent.choose_provider_for_task("Find the file that contains the CLI entrypoint")

            self.assertIsNotNone(decision)
            self.assertEqual(decision.provider_name, "ollama")

    def test_provider_registry_persists_connection_settings(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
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
                priority=60,
                api_base="https://api.openai.com/v1",
                api_key_env="OPENAI_API_KEY",
            )

            provider = agent.list_providers()[0]
            saved = config.runtime_store().load()

            self.assertEqual(provider.api_base, "https://api.openai.com/v1")
            self.assertEqual(provider.api_key_env, "OPENAI_API_KEY")
            self.assertEqual(saved["providers"][0]["api_base"], "https://api.openai.com/v1")
            self.assertEqual(saved["providers"][0]["api_key_env"], "OPENAI_API_KEY")

    def test_simple_task_override_persists_and_affects_agent_choice(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            agent = AriAgent(config)
            agent.initialize()
            agent.add_provider(
                name="cheap",
                kind="ollama",
                model_name="gemma3:4b",
                local=True,
                paid=False,
                reasoning_level="low",
                quality=0.45,
                speed=0.85,
                cost_tier="cheap",
                priority=80,
            )
            agent.add_provider(
                name="premium",
                kind="openai",
                model_name="gpt-5",
                local=False,
                paid=True,
                reasoning_level="high",
                quality=0.95,
                speed=0.6,
                cost_tier="premium",
                priority=60,
            )
            agent.set_simple_task_model("premium", "gpt-5")

            decision = agent.choose_provider_for_task("List the workspace files")
            saved = config.runtime_store().load()

            self.assertIsNotNone(decision)
            self.assertEqual(decision.provider_name, "premium")
            self.assertEqual(saved["provider_overrides"]["simple"]["provider_name"], "premium")
            self.assertEqual(saved["provider_overrides"]["simple"]["model_name"], "gpt-5")

    def test_primary_override_persists_and_affects_non_simple_agent_choice(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            agent = AriAgent(config)
            agent.initialize()
            agent.add_provider(
                name="cheap",
                kind="ollama",
                model_name="gemma3:4b",
                local=True,
                paid=False,
                reasoning_level="low",
                quality=0.45,
                speed=0.85,
                cost_tier="cheap",
                priority=80,
            )
            agent.add_provider(
                name="premium",
                kind="openai",
                model_name="gpt-5",
                local=False,
                paid=True,
                reasoning_level="high",
                quality=0.95,
                speed=0.6,
                cost_tier="premium",
                priority=60,
            )
            agent.set_primary_model("cheap", "gemma3:4b")

            decision = agent.choose_provider_for_task("Design a production architecture migration with deep analysis")
            saved = config.runtime_store().load()

            self.assertIsNotNone(decision)
            self.assertEqual(decision.provider_name, "cheap")
            self.assertEqual(saved["provider_overrides"]["primary"]["provider_name"], "cheap")
            self.assertEqual(saved["provider_overrides"]["primary"]["model_name"], "gemma3:4b")

    def test_delete_provider_cleans_related_overrides(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            agent = AriAgent(config)
            agent.initialize()
            agent.add_provider(
                name="ollama",
                kind="ollama",
                model_name="gemma3:4b",
                local=True,
                paid=False,
                reasoning_level="low",
            )
            agent.set_primary_model("ollama", "gemma3:4b")
            agent.set_simple_task_model("ollama", "gemma3:4b")

            removed = agent.remove_provider("ollama")
            saved = config.runtime_store().load()

            self.assertTrue(removed)
            self.assertEqual(saved["providers"], [])
            self.assertEqual(saved.get("provider_overrides", {}), {})

    def test_disable_provider_persists_enabled_flag(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            agent = AriAgent(config)
            agent.initialize()
            agent.add_provider(
                name="openai",
                kind="openai",
                model_name="gpt-5",
                paid=True,
                reasoning_level="high",
            )

            changed = agent.set_provider_enabled("openai", False)
            provider = agent.list_providers()[0]

            self.assertTrue(changed)
            self.assertFalse(provider.enabled)

    def test_request_marker_makes_router_wait_for_min_interval(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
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
            self.assertGreaterEqual(provider.models[0].rate_limit.min_interval_sec, 1.0)

    def test_old_runtime_limit_fields_are_read_and_rewritten(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            config.runtime_config_path.parent.mkdir(parents=True, exist_ok=True)
            config.runtime_config_path.write_text(
                """
{
  "providers": [
    {
      "name": "legacy",
      "kind": "openai",
      "models": [
        {
          "name": "legacy-model",
          "rate_limit": {
            "min_interval_sec": 2,
            "learned_interval_sec": 7,
            "cooldown_until": 0,
            "last_request_at": 10,
            "last_429_at": 12,
            "consecutive_429": 3
          }
        }
      ]
    }
  ]
}
                """.strip(),
                encoding="utf-8",
            )
            agent = AriAgent(config)
            agent.initialize()

            provider = agent.list_providers()[0]
            model = provider.models[0]
            self.assertEqual(model.rate_limit.last_limit_at, 12.0)
            self.assertEqual(model.rate_limit.consecutive_limit_hits, 3)

            agent.provider_registry.save_provider(provider)
            saved = config.runtime_store().load()
            rate_limit = saved["providers"][0]["models"][0]["rate_limit"]
            self.assertEqual(rate_limit["last_limit_at"], 12.0)
            self.assertEqual(rate_limit["consecutive_limit_hits"], 3)
            self.assertNotIn("last_429_at", rate_limit)
            self.assertNotIn("consecutive_429", rate_limit)

    def test_agent_only_learns_delay_for_pacing_errors(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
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
                priority=60,
            )

            category = agent.report_provider_error(
                "premium",
                "gpt-5",
                message="This model's maximum context length is 128000 tokens.",
                status_code=400,
            )

            self.assertEqual(category, "context_limit")
            provider = agent.list_providers()[0]
            model = provider.models[0]
            self.assertEqual(model.rate_limit.learned_interval_sec, 0.0)
            self.assertEqual(model.rate_limit.consecutive_limit_hits, 0)


if __name__ == "__main__":
    unittest.main()
