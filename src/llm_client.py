"""Minimal OpenAI-compatible LLM client used by LLM-based analyzers.

Configuration is intentionally environment based so API secrets do not live in
source code or analyzer modules.

Required:
    LLM_API_KEY
    LLM_MODEL

Optional:
    LLM_API_URL       Full chat-completions endpoint. If unset, it is derived
                      from LLM_API_BASE + '/chat/completions'.
    LLM_API_BASE      Default: https://api.openai.com/v1
    LLM_TIMEOUT       Default: 60 seconds
    LLM_TEMPERATURE   Default: 0

The endpoint only needs to implement the common OpenAI-compatible
/chat/completions request/response shape.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any
from openai import OpenAI, AsyncOpenAI


@dataclass(frozen=True)
class LLMConfig:
    api_key: str
    model: str
    api_url: str
    timeout: float = 60.0
    temperature: float = 0.0

    @classmethod
    def from_env(cls) -> "LLMConfig":
        api_key = os.getenv("LLM_API_KEY", "").strip()
        model = os.getenv("LLM_MODEL", "").strip()
        base = os.getenv("LLM_API_BASE", "https://api.openai.com/v1").rstrip("/")

        if not api_key:
            raise RuntimeError("LLM_API_KEY is not set")
        if not model:
            raise RuntimeError("LLM_MODEL is not set")

        return cls(
            api_key=api_key,
            model=model,
            api_url=base,
            timeout=float(os.getenv("LLM_TIMEOUT", "60")),
            temperature=float(os.getenv("LLM_TEMPERATURE", "0")),
        )


class LLMClient:
    def __init__(self, config: LLMConfig | None = None):
        self.config = config or LLMConfig.from_env()
        self.client = OpenAI(
            api_key=self.config.api_key,
            base_url=self.config.api_url,  # 支持自定义 base_url
            timeout=self.config.timeout,
        )
        self.async_client = AsyncOpenAI( api_key=self.config.api_key, base_url=self.config.api_url, timeout=self.config.timeout, )

    def _params(self, *, system: str, user: str) -> dict[str, Any]:
        params = {
            "model": self.config.model,
            "instructions": system,
            "input": [
                {
                    "role": "user",
                    "content": f"{user}\n\nReturn the results in JSON format.",
                }
            ],
        }

        if os.getenv("LLM_DISABLE_JSON_MODE", "0") != "1":
            params["text"] = {"format": {"type": "json_object"}}

        return params

    def chat_json(self, *, system: str, user: str) -> dict[str, Any]:
        """Sync."""
        response = self.client.responses.create(
            **self._params(system=system, user=user)
        )
        return json.loads(response.output_text)

    async def achat_json(self, *, system: str, user: str) -> dict[str, Any]:
        """Async."""
        response = await self.async_client.responses.create(
            **self._params(system=system, user=user)
        )
        return json.loads(response.output_text)
