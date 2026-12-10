# Запуск: cd ai && .venv/bin/python -m unittest discover tests
import asyncio
import unittest

import httpx
import openai

from app.services.llm_service import LLMService, gather_or_cancel

EMBEDDING = {"object": "list", "model": "m", "data": [{"object": "embedding", "index": 0, "embedding": [0.1, 0.2]}],
             "usage": {"prompt_tokens": 1, "total_tokens": 1}}
CHAT = {"id": "c", "object": "chat.completion", "created": 0, "model": "m",
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": " summary "}}]}


class RetryTests(unittest.IsolatedAsyncioTestCase):
    def stub(self, responses: list):
        """LLMService зі справжніми клієнтами (і їхнім max_retries), що ходять у фейковий OpenRouter."""
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request.url.path)
            r = responses[min(len(calls), len(responses)) - 1]
            if isinstance(r, Exception):
                raise r
            status, body = r
            # retry-after-ms тримає backoff SDK на 1 мс, щоб тест був швидким
            return httpx.Response(status, json=body, headers={"retry-after-ms": "1"})

        http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        self.addAsyncCleanup(http.aclose)
        svc = LLMService(api_key="test")
        svc.client = svc.client.with_options(http_client=http)
        svc.ingest_client = svc.ingest_client.with_options(http_client=http)
        return svc, calls

    async def test_embedding_retries_429_and_503_then_succeeds(self):
        svc, calls = self.stub([(429, {"error": {"message": "rate"}}), (503, {"error": {"message": "down"}}), (200, EMBEDDING)])
        self.assertEqual(await svc.generate_embedding("text"), [0.1, 0.2])
        self.assertEqual(len(calls), 3)

    async def test_embedding_retries_timeout(self):
        svc, calls = self.stub([httpx.ConnectTimeout("slow"), (200, EMBEDDING)])
        self.assertEqual(await svc.generate_embedding("text"), [0.1, 0.2])
        self.assertEqual(len(calls), 2)

    async def test_summary_retries_503_then_succeeds(self):
        svc, calls = self.stub([(503, {"error": {"message": "down"}}), (200, CHAT)])
        self.assertEqual(await svc.summarize_section("t", ["a"]), "summary")
        self.assertEqual(len(calls), 2)

    async def test_400_fails_at_once_without_retry(self):
        svc, calls = self.stub([(400, {"error": {"message": "bad"}}), (200, EMBEDDING)])
        with self.assertRaises(openai.BadRequestError):
            await svc.generate_embedding("text")
        self.assertEqual(len(calls), 1)

    async def test_persistent_5xx_raises_after_bounded_retries(self):
        svc, calls = self.stub([(500, {"error": {"message": "down"}})])
        with self.assertRaises(openai.InternalServerError):
            await svc.summarize_section("t", ["a"])
        self.assertEqual(len(calls), 6)  # 1 + max_retries=5

    async def test_interactive_client_keeps_default_retries(self):
        svc, _ = self.stub([(200, CHAT)])
        self.assertEqual(svc.client.max_retries, 2)
        self.assertEqual(svc.ingest_client.max_retries, 5)

    async def test_gather_or_cancel_cancels_siblings_on_failure(self):
        sibling_done = False

        async def fail():
            raise RuntimeError("boom")

        async def slow():
            nonlocal sibling_done
            await asyncio.sleep(0.2)
            sibling_done = True

        with self.assertRaises(RuntimeError):
            await gather_or_cancel(fail(), slow())
        await asyncio.sleep(0.3)
        self.assertFalse(sibling_done)


if __name__ == "__main__":
    unittest.main()
