"""Synchronous AISJ Chat Completions client."""

import os
import time
from pathlib import Path
from typing import TypeVar

import httpx
from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, SecretStr

BASE_URL = "https://api.aisj.ai/v1"
MODELS = ("gpt-6.3-astra", "gpt-6.2-astra")
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    """Only stable failure categories and HTTP status codes reach callers."""


class LLMClient(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    api_key: SecretStr = Field(exclude=True, repr=False)
    model: str = MODELS[0]
    timeout: float = Field(default=60, gt=0, allow_inf_nan=False)
    retries: int = Field(default=2, ge=0, le=4)
    max_tokens: int = Field(default=4096, ge=1)

    @classmethod
    def from_env(cls, **options):
        for source in (os.environ, dotenv_values(ENV_FILE, interpolate=False)):
            url = (source.get("LLM_BASE_URL") or "").rstrip("/")
            key = source.get("AISJ_API_KEY")
            if not key and url in (BASE_URL, "https://api.aisj.ai"):
                key = source.get("LLM_API_KEY")
            if key and key.isascii() and key.isprintable() and " " not in key:
                options.setdefault("model", source.get("LLM_MODEL") or MODELS[0])
                return cls(api_key=SecretStr(key), **options)
        raise LLMError("missing or invalid AISJ credentials")

    def generate(self, prompt: str, schema: type[T] | None = None) -> str | T:
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "reasoning_effort": "medium",
            "max_completion_tokens": self.max_tokens,
        }
        if schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "result",
                    "strict": True,
                    "schema": schema.model_json_schema(),
                },
            }
        with httpx.Client(
            timeout=self.timeout, trust_env=False, follow_redirects=False
        ) as client:
            response = self._post(client, payload)
        try:
            choice = response.json()["choices"][0]
            message = choice["message"]
            content = message["content"]
            if (
                choice["finish_reason"] == "stop"
                and not message.get("refusal")
                and isinstance(content, str)
                and content.strip()
            ):
                if schema is None:
                    return content
                return schema.model_validate_json(content, strict=True)
        except (
            ValueError,
            KeyError,
            IndexError,
            TypeError,
            AttributeError,
            RecursionError,
        ):
            pass
        raise LLMError("invalid, refused or incomplete response")

    def _post(self, client: httpx.Client, payload: dict) -> httpx.Response:
        for attempt in range(self.retries + 1):
            try:
                response = client.post(
                    BASE_URL + "/chat/completions",
                    headers={
                        "Authorization": "Bearer " + self.api_key.get_secret_value()
                    },
                    json=payload,
                )
            except httpx.TimeoutException:
                error = "timeout"
            except (httpx.NetworkError, httpx.RemoteProtocolError):
                error = "network error"
            except (httpx.HTTPError, ValueError):
                error = "request failed"
                break
            else:
                if response.is_success:
                    return response
                error = f"HTTP {response.status_code}"
                if response.status_code not in (408, 429, 500, 502, 503, 504):
                    break
            if attempt < self.retries:
                time.sleep(2**attempt)
        raise LLMError(error)
