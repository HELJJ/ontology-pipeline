"""One-shot DeepSeek JSON transport for the isolated ontology continuation."""

import json
import os
from typing import Literal

import httpx
from pydantic import SecretStr

from src.common.llm_client import LLMClient, LLMError

MODEL = "deepseek-v4-pro"
URL = "https://api.deepseek.com/chat/completions"


def payload(prompt, schema):
    if not schema:
        raise LLMError("structured output required")
    instructions = (
        "只输出一个符合以下 JSON Schema 的 JSON 对象，不加代码围栏。"
        "所有数组下标均从0开始，保持原文标点与空格。"
        "术语定义问题只问该术语，系数限值问题须说明具体工况和用途。"
        "定义中未明确给出的属性或层级请省略。\n"
        + json.dumps(
            schema.model_json_schema(), ensure_ascii=False, separators=(",", ":")
        )
    )
    return {
        "model": MODEL,
        "max_tokens": 8192,
        "thinking": {"type": "disabled"},
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": instructions},
            {"role": "user", "content": prompt},
        ],
    }


class DeepSeek(LLMClient):
    model: Literal["deepseek-v4-pro"] = MODEL
    retries: Literal[0] = 0
    max_tokens: Literal[8192] = 8192
    timeout: float = 180

    @classmethod
    def from_env(cls):
        key = os.environ.pop("DEEPSEEK_API_KEY", "")
        if not key or not key.isascii() or not key.isprintable() or " " in key:
            raise LLMError("invalid DeepSeek credentials")
        return cls(api_key=SecretStr(key))

    def _post(self, client, payload):
        raise LLMError("legacy transport disabled")

    def generate(self, prompt, schema=None):
        if (self.model, self.retries, self.max_tokens) != (MODEL, 0, 8192):
            raise LLMError("unexpected configuration")
        body = payload(prompt, schema)
        try:
            with httpx.Client(
                timeout=self.timeout, trust_env=False, follow_redirects=False
            ) as client:
                response = client.post(
                    URL,
                    headers={
                        "Authorization": "Bearer " + self.api_key.get_secret_value()
                    },
                    json=body,
                )
            if response.status_code != 200:
                raise LLMError(f"HTTP {response.status_code}")
            choice = response.json()["choices"][0]
            msg = choice["message"]
            if (
                choice["finish_reason"] == "stop"
                and not msg.get("refusal")
                and isinstance(msg["content"], str)
            ):
                return schema.model_validate_json(msg["content"], strict=True)
        except (
            httpx.HTTPError,
            ValueError,
            KeyError,
            IndexError,
            TypeError,
            AttributeError,
            RecursionError,
        ):
            pass
        raise LLMError("failed or incomplete DeepSeek response")
