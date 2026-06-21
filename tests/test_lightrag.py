import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ari_agent.lightrag import HTTPResponse, LightRAGClient, LightRAGProfile


class LightRAGClientTest(unittest.TestCase):
    def test_ingest_text_uses_documents_text_endpoint(self) -> None:
        captured = {}

        def fake_transport(http_request):
            captured["url"] = http_request.url
            captured["payload"] = json.loads(http_request.body.decode("utf-8"))
            return HTTPResponse(status_code=200, headers={}, body=json.dumps({"track_id": "trk-123"}).encode("utf-8"))

        client = LightRAGClient(
            LightRAGProfile(backend="lightrag", api_base="http://127.0.0.1:9621"),
            transport=fake_transport,
        )

        track_id = client.ingest_text("LightRAG Notes", "Chunk me", source="research")

        self.assertEqual(track_id, "trk-123")
        self.assertEqual(captured["url"], "http://127.0.0.1:9621/documents/text")
        self.assertEqual(captured["payload"]["text"], "Chunk me")
        self.assertEqual(captured["payload"]["description"], "LightRAG Notes")

    def test_query_uses_query_endpoint_and_extracts_context(self) -> None:
        captured = {}

        def fake_transport(http_request):
            captured["url"] = http_request.url
            captured["payload"] = json.loads(http_request.body.decode("utf-8"))
            payload = {
                "results": [
                    {
                        "title": "LightRAG Notes",
                        "content": "LightRAG supports local, global, hybrid, and mix modes.",
                        "source": "research",
                        "score": 0.82,
                    }
                ]
            }
            return HTTPResponse(status_code=200, headers={}, body=json.dumps(payload).encode("utf-8"))

        client = LightRAGClient(
            LightRAGProfile(backend="lightrag", api_base="http://127.0.0.1:9621"),
            transport=fake_transport,
        )

        results = client.query("Which query modes exist?", mode="mix", limit=3)

        self.assertEqual(captured["url"], "http://127.0.0.1:9621/query")
        self.assertEqual(captured["payload"]["query"], "Which query modes exist?")
        self.assertEqual(captured["payload"]["mode"], "mix")
        self.assertTrue(results)
        self.assertIn("hybrid", results[0].text)


if __name__ == "__main__":
    unittest.main()
