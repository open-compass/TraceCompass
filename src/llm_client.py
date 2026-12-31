"""Minimal OpenAI-compatible LLM client used by LLM-based analyzers.

Configuration is intentionally environment based so API secrets do not live in
source code or analyzer modules.

Required:
    LLM_API_KEY
    LLM_MODEL

Optional:
    LLM_API_BASE              Default: https://api.openai.com/v1 or https://api.anthropic.com
    LLM_PROVIDER              'openai' (default) or 'anthropic'
    LLM_API                   'responses' (default) or 'chat' for OpenAI provider
    LLM_TIMEOUT               Default: 60 seconds
    LLM_TEMPERATURE           Default: 0
    LLM_REASONING_EFFORT      Optional reasoning effort for OpenAI Responses (e.g. 'low', 'medium', 'high', 'max')
    LLM_MAX_IMAGE_BYTES       Max decoded bytes per attached image (default: 10 MiB)
    LLM_MAX_TOTAL_IMAGE_BYTES Max aggregate decoded image bytes per call (default: 32 MiB)
"""
from __future__ import annotations

import base64
import binascii
import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from anthropic import Anthropic, AsyncAnthropic
from openai import AsyncOpenAI, OpenAI

DEFAULT_MAX_IMAGE_BYTES = 10 * 1024 * 1024
DEFAULT_MAX_TOTAL_IMAGE_BYTES = 32 * 1024 * 1024


@dataclass(frozen=True)
class LLMConfig:
    api_key: str
    model: str
    api_url: str
    provider: str = "openai"
    api: str = "responses"
    timeout: float = 60.0
    temperature: float = 0.0
    reasoning_effort: str = ""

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
            api = None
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
            reasoning_effort=os.getenv("LLM_REASONING_EFFORT", "").strip().lower(),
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

    @staticmethod
    def _parse_json(raw: str | None) -> dict[str, Any]:
        """Parse a single JSON object, stripping an optional complete Markdown code fence."""
        text = (raw or "").strip()
        if not text:
            raise json.JSONDecodeError("Empty LLM response", "", 0)

        if text.startswith("```"):
            lines = text.splitlines()
            if len(lines) >= 3 and lines[0].strip().startswith("```") and lines[-1].strip() == "```":
                header = lines[0].strip()[3:].strip().lower()
                if header in ("", "json"):
                    text = "\n".join(lines[1:-1]).strip()

        parsed = json.loads(text)
        if not isinstance(parsed, dict):
            raise ValueError(f"Expected JSON object from LLM, got {type(parsed).__name__}")
        return parsed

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
        return self._parse_json(response.choices[0].message.content)

    async def _openai_achat(self, *, system: str, user: str) -> dict[str, Any]:
        response = await self.async_client.chat.completions.create(
            **self._openai_chat_params(system=system, user=user)
        )
        return self._parse_json(response.choices[0].message.content)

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
        if self.config.reasoning_effort:
            params["reasoning"] = {"effort": self.config.reasoning_effort}
        if os.getenv("LLM_DISABLE_JSON_MODE", "0") != "1":
            params["text"] = {"format": {"type": "json_object"}}
        return params

    def _openai_responses(self, *, system: str, user: str) -> dict[str, Any]:
        response = self.client.responses.create(
            **self._openai_responses_params(system=system, user=user)
        )
        return self._parse_json(response.output_text)

    async def _openai_aresponses(self, *, system: str, user: str) -> dict[str, Any]:
        response = await self.async_client.responses.create(
            **self._openai_responses_params(system=system, user=user)
        )
        return self._parse_json(response.output_text)

    # ---- Anthropic ---------------------------------------------------------
    def _anthropic_params(self, *, system: str, user: str) -> dict[str, Any]:
        return {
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

    @staticmethod
    def _extract_anthropic_text(response: Any) -> str:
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
        return self._parse_json(self._extract_anthropic_text(response))

    async def _anthropic_achat_json(self, *, system: str, user: str) -> dict[str, Any]:
        response = await self.async_client.messages.create(
            **self._anthropic_params(system=system, user=user)
        )
        return self._parse_json(self._extract_anthropic_text(response))

    # ---- Public Text API ---------------------------------------------------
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

    # ---- Multimodal JSON helpers (image + text interleaved) ---------------
    @staticmethod
    def _detect_image_mime(data: bytes) -> str:
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if data.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return "image/webp"
        if data.startswith((b"GIF87a", b"GIF89a")):
            return "image/gif"
        raise ValueError("Unsupported or invalid image data (expected PNG, JPEG, WEBP, or GIF)")

    @classmethod
    def _encode_image_part(cls, path: str, *, max_bytes: int) -> tuple[str, str, int]:
        p = Path(path)
        st = p.stat()
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Image path is not a regular file: {path}")
        if st.st_size > max_bytes:
            raise ValueError(f"Image exceeds max size ({st.st_size} > {max_bytes} bytes): {path}")
        with p.open("rb") as f:
            data = f.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError(f"Image exceeds max size ({len(data)} > {max_bytes} bytes): {path}")
        mime = cls._detect_image_mime(data)
        return mime, base64.b64encode(data).decode("ascii"), len(data)

    @classmethod
    def _validate_base64_image(cls, b64: str, *, max_bytes: int) -> tuple[str, str, int]:
        cleaned = (b64 or "").strip()
        if not cleaned:
            raise ValueError("Empty base64 image payload")
        try:
            data = base64.b64decode(cleaned, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("Invalid base64 image payload") from exc
        if len(data) > max_bytes:
            raise ValueError(f"Base64 image exceeds max size ({len(data)} > {max_bytes} bytes)")
        mime = cls._detect_image_mime(data)
        return mime, base64.b64encode(data).decode("ascii"), len(data)

    def _build_mm_content(
        self,
        parts: Sequence[dict[str, Any]],
        *,
        mode: str,
    ) -> list[dict[str, Any]]:
        max_img = int(os.getenv("LLM_MAX_IMAGE_BYTES", str(DEFAULT_MAX_IMAGE_BYTES)))
        max_total = int(os.getenv("LLM_MAX_TOTAL_IMAGE_BYTES", str(DEFAULT_MAX_TOTAL_IMAGE_BYTES)))
        total_img_bytes = 0
        out: list[dict[str, Any]] = []

        def _append_image(mime: str, b64: str, nbytes: int) -> None:
            nonlocal total_img_bytes
            total_img_bytes += nbytes
            if total_img_bytes > max_total:
                raise ValueError(
                    f"Aggregate image bytes ({total_img_bytes}) exceed LLM_MAX_TOTAL_IMAGE_BYTES ({max_total})"
                )
            if mode == "responses":
                out.append({"type": "input_image", "image_url": f"data:{mime};base64,{b64}"})
            elif mode == "chat":
                out.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
            else:
                out.append({
                    "type": "image",
                    "source": {"type": "base64", "media_type": mime, "data": b64},
                })

        for part in parts:
            ptype = part.get("type")
            if ptype == "text":
                text = str(part.get("text") or "")
                out.append({"type": "input_text" if mode == "responses" else "text", "text": text})
            elif ptype == "image_path":
                mime, b64, nbytes = self._encode_image_part(str(part.get("path") or ""), max_bytes=max_img)
                _append_image(mime, b64, nbytes)
            elif ptype == "image_base64":
                mime, b64, nbytes = self._validate_base64_image(str(part.get("data") or ""), max_bytes=max_img)
                _append_image(mime, b64, nbytes)
            else:
                raise ValueError(f"Unsupported multimodal part type: {ptype!r}")

        out.append({
            "type": "input_text" if mode == "responses" else "text",
            "text": "\nReturn the results in JSON format.",
        })
        return out

    def _build_mm_request(
        self,
        *,
        system: str,
        parts: Sequence[dict[str, Any]],
    ) -> tuple[str, dict[str, Any]]:
        if self.config.provider == "anthropic":
            content = self._build_mm_content(parts, mode="anthropic")
            return "anthropic", {
                "model": self.config.model,
                "max_tokens": int(os.getenv("LLM_MAX_TOKENS", "4096")),
                "system": system,
                "messages": [{"role": "user", "content": content}],
            }

        if self.config.api == "responses":
            content = self._build_mm_content(parts, mode="responses")
            params: dict[str, Any] = {
                "model": self.config.model,
                "instructions": system,
                "input": [{"role": "user", "content": content}],
            }
            if self.config.reasoning_effort:
                params["reasoning"] = {"effort": self.config.reasoning_effort}
            if os.getenv("LLM_DISABLE_JSON_MODE", "0") != "1":
                params["text"] = {"format": {"type": "json_object"}}
            return "responses", params

        content = self._build_mm_content(parts, mode="chat")
        params = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ],
        }
        if os.getenv("LLM_DISABLE_JSON_MODE", "0") != "1":
            params["response_format"] = {"type": "json_object"}
        return "chat", params

    def chat_json_with_images(
        self,
        *,
        system: str,
        parts: Sequence[dict[str, Any]],
    ) -> dict[str, Any]:
        """Sync multimodal JSON call using the synchronous SDK client."""
        mode, params = self._build_mm_request(system=system, parts=parts)
        if mode == "anthropic":
            response = self.client.messages.create(**params)
            return self._parse_json(self._extract_anthropic_text(response))
        if mode == "responses":
            response = self.client.responses.create(**params)
            return self._parse_json(response.output_text)
        response = self.client.chat.completions.create(**params)
        return self._parse_json(response.choices[0].message.content)

    async def achat_json_with_images(
        self,
        *,
        system: str,
        parts: Sequence[dict[str, Any]],
    ) -> dict[str, Any]:
        """Async multimodal JSON call accepting interleaved text and image_path/image_base64 parts."""
        mode, params = self._build_mm_request(system=system, parts=parts)
        if mode == "anthropic":
            response = await self.async_client.messages.create(**params)
            return self._parse_json(self._extract_anthropic_text(response))
        if mode == "responses":
            response = await self.async_client.responses.create(**params)
            return self._parse_json(response.output_text)
        response = await self.async_client.chat.completions.create(**params)
        return self._parse_json(response.choices[0].message.content)
