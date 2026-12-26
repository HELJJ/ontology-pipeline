"""Offline protocol tests. Use --probe to opt into paid requests."""

import os
import sys
import unittest
from unittest.mock import patch

import httpx
from pydantic import BaseModel, ConfigDict

from src.common.llm_client import BASE_URL, MODELS, LLMClient, LLMError


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: int


def reply(content='{"answer":4}', finish="stop", refusal=None):
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "finish_reason": finish,
                    "message": {"content": content, "refusal": refusal},
                }
            ]
        },
    )


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.client = LLMClient(api_key="sentinel")
        post = patch("httpx.Client.post")
        self.post = post.start()
        self.addCleanup(post.stop)

    @patch.dict(os.environ, {"LLM_API_KEY": "unrelated"}, clear=True)
    @patch("src.common.llm_client.dotenv_values")
    def test_config(self, env):
        env.return_value = {"LLM_BASE_URL": BASE_URL}
        with self.assertRaises(LLMError):
            LLMClient.from_env()
        env.return_value["LLM_API_KEY"] = "sentinel"
        self.assertEqual(LLMClient.from_env(), self.client)
        self.assertNotIn("sentinel", repr(self.client))
        self.assertNotIn("api_key", self.client.model_dump())

    def test_schema(self):
        self.post.return_value = reply()
        self.assertEqual(self.client.generate("2+2", Answer), Answer(answer=4))
        args, kwargs = self.post.call_args
        self.assertEqual(args, (BASE_URL + "/chat/completions",))
        body = kwargs["json"]
        self.assertEqual(body["model"], "gpt-6.3-astra")
        self.assertEqual(body["reasoning_effort"], "medium")
        self.assertEqual(
            body["response_format"]["json_schema"],
            {"name": "result", "strict": True, "schema": Answer.model_json_schema()},
        )

    @patch("src.common.llm_client.time.sleep")
    def test_transient(self, sleep):
        self.post.side_effect = [
            httpx.ReadTimeout("sentinel"),
            httpx.Response(429),
            reply("ok"),
        ]
        self.assertEqual(self.client.generate("ping"), "ok")
        self.assertEqual(sleep.call_count, 2)

    @patch("src.common.llm_client.time.sleep")
    def test_limit(self, sleep):
        self.post.side_effect = httpx.ConnectTimeout("sentinel")
        with self.assertRaisesRegex(LLMError, "^timeout$") as caught:
            self.client.generate("ping")
        self.assertIsNone(caught.exception.__context__)
        self.assertEqual(self.post.call_count, 3)

    def test_fail_closed(self):
        for response in [
            httpx.Response(401, text="sentinel"),
            httpx.Response(307),
            httpx.Response(200, text="sentinel"),
            reply('{"answer":"4"}'),
            reply('{"answer":4,"extra":1}'),
            reply(finish="length"),
            reply(refusal="sentinel"),
        ]:
            with self.subTest(status=response.status_code):
                self.post.reset_mock()
                self.post.return_value = response
                with self.assertRaises(LLMError) as caught:
                    self.client.generate("sentinel", Answer)
                self.assertNotIn("sentinel", str(caught.exception))
                self.assertIsNone(caught.exception.__context__)
                self.post.assert_called_once()


def probe():
    failed = False
    for model in MODELS:
        try:
            client = LLMClient.from_env(model=model, retries=0, max_tokens=256)
            result = client.generate(
                "Return 2+2 as JSON with integer field answer.", Answer
            )
            if result != Answer(answer=4):
                raise LLMError("incorrect answer")
        except LLMError as exc:
            print(model, "medium json_schema:", exc)
            failed = True
        else:
            print(model, "medium json_schema: passed")
    return int(failed)


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        raise SystemExit(probe())
    unittest.main()
