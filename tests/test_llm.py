import json
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ari_agent.llm import HTTPResponse, ProviderLLMClient
from ari_agent.provider_routing import ProviderProfile


class ProviderLLMClientTest(unittest.TestCase):
    def test_openai_compatible_request_shape(self) -> None:
        old_key = os.environ.get("ARI_TEST_OPENAI_KEY")
        os.environ["ARI_TEST_OPENAI_KEY"] = "secret"
        try:
            captured = {}

            def fake_transport(http_request):
                captured["url"] = http_request.url
                captured["headers"] = http_request.headers
                captured["payload"] = json.loads(http_request.body.decode("utf-8"))
                response_payload = {
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "summary": "Compact summary",
                                        "steps": [
                                            {
                                                "title": "Inspect",
                                                "objective": "Inspect the workspace.",
                                                "command": "pwd",
                                                "verification_hint": "Path is visible.",
                                            }
                                        ],
                                    }
                                )
                            }
                        }
                    ]
                }
                return HTTPResponse(status_code=200, headers={}, body=json.dumps(response_payload).encode("utf-8"))

            client = ProviderLLMClient(transport=fake_transport)
            provider = ProviderProfile(
                name="premium",
                kind="openai",
                api_base="https://api.openai.com/v1",
                api_key_env="ARI_TEST_OPENAI_KEY",
            )

            payload = client.create_plan_payload(provider, "gpt-5", "Inspect the workspace")

            self.assertEqual(captured["url"], "https://api.openai.com/v1/chat/completions")
            self.assertEqual(captured["headers"]["Authorization"], "Bearer secret")
            self.assertEqual(captured["payload"]["model"], "gpt-5")
            self.assertEqual(payload["summary"], "Compact summary")
        finally:
            if old_key is None:
                os.environ.pop("ARI_TEST_OPENAI_KEY", None)
            else:
                os.environ["ARI_TEST_OPENAI_KEY"] = old_key

    def test_ollama_request_shape(self) -> None:
        captured = {}

        def fake_transport(http_request):
            captured["url"] = http_request.url
            captured["payload"] = json.loads(http_request.body.decode("utf-8"))
            response_payload = {
                "message": {
                    "content": json.dumps(
                        {
                            "summary": "Local summary",
                            "steps": [
                                {
                                    "title": "Inspect",
                                    "objective": "Inspect the current workspace.",
                                    "command": "pwd",
                                    "verification_hint": "Path is visible.",
                                }
                            ],
                        }
                    )
                }
            }
            return HTTPResponse(status_code=200, headers={}, body=json.dumps(response_payload).encode("utf-8"))

        client = ProviderLLMClient(transport=fake_transport)
        provider = ProviderProfile(
            name="local",
            kind="ollama",
            api_base="http://127.0.0.1:11434",
        )

        payload = client.create_plan_payload(provider, "gemma3:4b", "Inspect the workspace")

        self.assertEqual(captured["url"], "http://127.0.0.1:11434/api/chat")
        self.assertEqual(captured["payload"]["model"], "gemma3:4b")
        self.assertEqual(captured["payload"]["format"], "json")
        self.assertFalse(captured["payload"]["stream"])
        self.assertEqual(payload["summary"], "Local summary")


if __name__ == "__main__":
    unittest.main()
