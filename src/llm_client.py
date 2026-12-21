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
from anthropic import Anthropic, AsyncAnthropic


@dataclass(frozen=True)
class LLMConfig:
    api_key: str
    model: str
    api_url: str
    provider: str = "openai"
    api: str = "responses"
    timeout: float = 60.0
    temperature: float = 0.0

    @classmethod
    def from_env(cls) -> "LLMConfig":
        api_key = os.getenv("LLM_API_KEY", "").strip()
        model = os.getenv("LLM_MODEL", "").strip()
        provider = os.getenv("LLM_PROVIDER", "openai").strip().lower()

        if not api_key:
            raise RuntimeError("LLM_API_KEY is not set")
        if not model:
            raise RuntimeError("LLM_MODEL is not set")

        if provider not in ("openai", "anthropic"):
            raise RuntimeError(f"Unsupported LLM_PROVIDER: {provider!r}")

        if provider == "anthropic":
            default_base = "https://api.anthropic.com"
            api=None
        else:
            default_base = "https://api.openai.com/v1"
            api = os.getenv("LLM_API", "responses").strip().lower()
            if api not in ("chat", "responses"):
                raise RuntimeError(f"Unsupported LLM_API: {api!r}")

        base = os.getenv("LLM_API_BASE", default_base).rstrip("/")

        return cls(
            api_key=api_key,
            model=model,
            api_url=base,
            provider=provider,
            api=api,
            timeout=float(os.getenv("LLM_TIMEOUT", "60")),
            temperature=float(os.getenv("LLM_TEMPERATURE", "0")),
        )


class LLMClient:
    def __init__(self, config: LLMConfig | None = None):
        self.config = config or LLMConfig.from_env()

        if self.config.provider == "anthropic":
            self.client = Anthropic(
                api_key=self.config.api_key,
                base_url=self.config.api_url,
                timeout=self.config.timeout,
            )
            self.async_client = AsyncAnthropic(
                api_key=self.config.api_key,
                base_url=self.config.api_url,
                timeout=self.config.timeout,
            )
        else:
            self.client = OpenAI(
                api_key=self.config.api_key,
                base_url=self.config.api_url,
                timeout=self.config.timeout,
            )
            self.async_client = AsyncOpenAI(
                api_key=self.config.api_key,
                base_url=self.config.api_url,
                timeout=self.config.timeout,
            )

    # ---- OpenAI-compatible: chat/completions ------------------------------
    def _openai_chat_params(self, *, system: str, user: str) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": f"{user}\n\nReturn the results in JSON format."},
            ],
        }
        if os.getenv("LLM_DISABLE_JSON_MODE", "0") != "1":
            params["response_format"] = {"type": "json_object"}
        return params

    def _openai_chat(self, *, system: str, user: str) -> dict[str, Any]:
        response = self.client.chat.completions.create(
            **self._openai_chat_params(system=system, user=user)
        )
        return json.loads(response.choices[0].message.content)

    async def _openai_achat(self, *, system: str, user: str) -> dict[str, Any]:
        response = await self.async_client.chat.completions.create(
            **self._openai_chat_params(system=system, user=user)
        )
        return json.loads(response.choices[0].message.content)

    # ---- OpenAI-compatible: responses -------------------------------------
    def _openai_responses_params(self, *, system: str, user: str) -> dict[str, Any]:
        params: dict[str, Any] = {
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

    def _openai_responses(self, *, system: str, user: str) -> dict[str, Any]:
        response = self.client.responses.create(
            **self._openai_responses_params(system=system, user=user)
        )
        return json.loads(response.output_text)

    async def _openai_aresponses(self, *, system: str, user: str) -> dict[str, Any]:
        response = await self.async_client.responses.create(
            **self._openai_responses_params(system=system, user=user)
        )
        return json.loads(response.output_text)

    # ---- Anthropic ---------------------------------------------------------
    def _anthropic_params(self, *, system: str, user: str) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model": self.config.model,
            "max_tokens": int(os.getenv("LLM_MAX_TOKENS", "4096")),
            "system": system,
            "messages": [
                {
                    "role": "user",
                    "content": f"{user}\n\nReturn the results in JSON format.",
                }
            ],
        }
        return params

    @staticmethod
    def _extract_anthropic_text(response: Any) -> str:
        # response.content is a list of blocks; concatenate text blocks.
        parts = []
        for block in getattr(response, "content", []) or []:
            text = getattr(block, "text", None)
            if text:
                parts.append(text)
        return "".join(parts)

    def _anthropic_chat_json(self, *, system: str, user: str) -> dict[str, Any]:
        response = self.client.messages.create(
            **self._anthropic_params(system=system, user=user)
        )
        return json.loads(self._extract_anthropic_text(response))

    async def _anthropic_achat_json(self, *, system: str, user: str) -> dict[str, Any]:
        response = await self.async_client.messages.create(
            **self._anthropic_params(system=system, user=user)
        )
        return json.loads(self._extract_anthropic_text(response))

    # ---- Public API --------------------------------------------------------
    def chat_json(self, *, system: str, user: str) -> dict[str, Any]:
        """Sync."""
        if self.config.provider == "anthropic":
            return self._anthropic_chat_json(system=system, user=user)
        if self.config.api == "responses":
            return self._openai_responses(system=system, user=user)
        return self._openai_chat(system=system, user=user)

    async def achat_json(self, *, system: str, user: str) -> dict[str, Any]:
        """Async."""
        if self.config.provider == "anthropic":
            return await self._anthropic_achat_json(system=system, user=user)
        if self.config.api == "responses":
            return await self._openai_aresponses(system=system, user=user)
        return await self._openai_achat(system=system, user=user)
