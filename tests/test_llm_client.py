"""Unit tests for LLMClient enhancements and webapp.reporting_cn rendering."""
from __future__ import annotations

import asyncio
import base64
import json
import struct
import sys
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from llm_client import LLMClient, LLMConfig


def _tiny_png_bytes(rgb: tuple[int, int, int] = (12, 34, 56)) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + bytes(rgb) * 2 for _ in range(2))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def _write_png(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_tiny_png_bytes())
    return path


def _make_stub_client(
    *,
    provider: str = "openai",
    api: str = "responses",
    reasoning_effort: str = "",
) -> tuple[LLMClient, list[dict[str, Any]], list[dict[str, Any]]]:
    """Create an LLMClient with mocked sync and async SDK endpoints."""
    cfg = LLMConfig(
        api_key="test-key",
        model="test-model",
        api_url="https://example.invalid/v1",
        provider=provider,
        api=api,
        timeout=5.0,
        temperature=0.0,
        reasoning_effort=reasoning_effort,
    )
    inst = object.__new__(LLMClient)
    inst.config = cfg
    sync_calls: list[dict[str, Any]] = []
    async_calls: list[dict[str, Any]] = []

    if provider == "anthropic":
        def _sync_create(**kwargs: Any) -> Any:
            sync_calls.append(kwargs)
            return SimpleNamespace(content=[SimpleNamespace(text='```json\n{"ok": true, "mode": "anthropic"}\n```')])

        async def _async_create(**kwargs: Any) -> Any:
            async_calls.append(kwargs)
            return SimpleNamespace(content=[SimpleNamespace(text='{"ok": true, "mode": "anthropic_async"}')])

        inst.client = SimpleNamespace(messages=SimpleNamespace(create=_sync_create))
        inst.async_client = SimpleNamespace(messages=SimpleNamespace(create=_async_create))
    elif api == "responses":
        def _sync_create(**kwargs: Any) -> Any:
            sync_calls.append(kwargs)
            return SimpleNamespace(output_text='```json\n{"ok": true, "mode": "responses"}\n```')

        async def _async_create(**kwargs: Any) -> Any:
            async_calls.append(kwargs)
            return SimpleNamespace(output_text='{"ok": true, "mode": "responses_async"}')

        inst.client = SimpleNamespace(responses=SimpleNamespace(create=_sync_create))
        inst.async_client = SimpleNamespace(responses=SimpleNamespace(create=_async_create))
    else:
        def _sync_create(**kwargs: Any) -> Any:
            sync_calls.append(kwargs)
            msg = SimpleNamespace(content='{"ok": true, "mode": "chat"}')
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

        async def _async_create(**kwargs: Any) -> Any:
            async_calls.append(kwargs)
            msg = SimpleNamespace(content='```json\n{"ok": true, "mode": "chat_async"}\n```')
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

        inst.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=_sync_create)))
        inst.async_client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=_async_create)))

    return inst, sync_calls, async_calls


def test_parse_json_strict_fence_and_rejections() -> None:
    assert LLMClient._parse_json('{"a": 1}') == {"a": 1}
    assert LLMClient._parse_json('```json\n{"a": 1, "note": "has } brace"}\n```') == {
        "a": 1,
        "note": "has } brace",
    }
    assert LLMClient._parse_json('```\n{"nested": {"k": "v"}}\n```') == {"nested": {"k": "v"}}

    for empty in ("", "   ", None):
        with pytest.raises(json.JSONDecodeError):
            LLMClient._parse_json(empty)

    for non_dict in ("[1, 2]", '"hello"', "42", "true", "null"):
        with pytest.raises(ValueError):
            LLMClient._parse_json(non_dict)

    for bad in (
        '[{"a": 1},',
        '{"a": 1} trailing',
        'Here is the JSON:\n```json\n{"a": 1}\n```',
        '```json\n{"a": 1}\n```\nextra text',
        '```python\n{"a": 1}\n```',
    ):
        with pytest.raises(json.JSONDecodeError):
            LLMClient._parse_json(bad)


def test_reasoning_effort_from_env_and_responses_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_API", "responses")
    monkeypatch.setenv("LLM_REASONING_EFFORT", "Max")

    cfg = LLMConfig.from_env()
    assert cfg.reasoning_effort == "max"

    resp_client, _, _ = _make_stub_client(provider="openai", api="responses", reasoning_effort="max")
    assert resp_client._openai_responses_params(system="s", user="u")["reasoning"] == {"effort": "max"}
    _, mm_resp = resp_client._build_mm_request(system="s", parts=[{"type": "text", "text": "hi"}])
    assert mm_resp["reasoning"] == {"effort": "max"}

    no_effort_client, _, _ = _make_stub_client(provider="openai", api="responses", reasoning_effort="")
    assert "reasoning" not in no_effort_client._openai_responses_params(system="s", user="u")

    chat_client, _, _ = _make_stub_client(provider="openai", api="chat", reasoning_effort="max")
    assert "reasoning" not in chat_client._openai_chat_params(system="s", user="u")
    _, mm_chat = chat_client._build_mm_request(system="s", parts=[{"type": "text", "text": "hi"}])
    assert "reasoning" not in mm_chat

    anth_client, _, _ = _make_stub_client(provider="anthropic", api="", reasoning_effort="max")
    assert "reasoning" not in anth_client._anthropic_params(system="s", user="u")
    _, mm_anth = anth_client._build_mm_request(system="s", parts=[{"type": "text", "text": "hi"}])
    assert "reasoning" not in mm_anth


def test_multimodal_image_validation_and_byte_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    png_path = _write_png(tmp_path / "ok.png")
    fake_png = tmp_path / "disguised.png"
    fake_png.write_text("# Not actually a PNG image\n", encoding="utf-8")

    client, _, _ = _make_stub_client(provider="openai", api="responses")

    # Magic bytes accepted for PNG, JPEG, WEBP, GIF
    assert client._detect_image_mime(_tiny_png_bytes()) == "image/png"
    assert client._detect_image_mime(b"\xff\xd8\xff\xe0" + b"\x00" * 10) == "image/jpeg"
    assert client._detect_image_mime(b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 4) == "image/webp"
    assert client._detect_image_mime(b"GIF89a" + b"\x00" * 6) == "image/gif"

    # Disguised non-image file and directory rejected cleanly
    with pytest.raises(ValueError, match="Unsupported or invalid image"):
        client._build_mm_content([{"type": "image_path", "path": str(fake_png)}], mode="responses")

    with pytest.raises(ValueError, match="not a regular file"):
        client._build_mm_content([{"type": "image_path", "path": str(tmp_path)}], mode="responses")

    # Invalid base64 or unsupported part type rejected
    with pytest.raises(ValueError, match="Invalid base64"):
        client._build_mm_content([{"type": "image_base64", "data": "%%%not-base64%%%"}], mode="chat")

    with pytest.raises(ValueError, match="Unsupported multimodal part type"):
        client._build_mm_content([{"type": "audio", "data": "abc"}], mode="chat")

    # Per-image and aggregate byte limits enforced across both image_path and image_base64
    png_size = png_path.stat().st_size
    png_b64 = base64.b64encode(png_path.read_bytes()).decode("ascii")

    monkeypatch.setenv("LLM_MAX_IMAGE_BYTES", str(png_size - 1))
    with pytest.raises(ValueError, match="exceeds max size"):
        client._build_mm_content([{"type": "image_path", "path": str(png_path)}], mode="responses")
    with pytest.raises(ValueError, match="exceeds max size"):
        client._build_mm_content([{"type": "image_base64", "data": png_b64}], mode="responses")

    monkeypatch.setenv("LLM_MAX_IMAGE_BYTES", str(png_size + 10))
    monkeypatch.setenv("LLM_MAX_TOTAL_IMAGE_BYTES", str(png_size + 5))
    with pytest.raises(ValueError, match="Aggregate image bytes"):
        client._build_mm_content(
            [
                {"type": "image_path", "path": str(png_path)},
                {"type": "image_base64", "data": png_b64},
            ],
            mode="anthropic",
        )


@pytest.mark.parametrize(
    ("provider", "api", "expected_sync", "expected_async", "img_type"),
    [
        ("openai", "responses", "responses", "responses_async", "input_image"),
        ("openai", "chat", "chat", "chat_async", "image_url"),
        ("anthropic", "", "anthropic", "anthropic_async", "image"),
    ],
)
def test_sync_and_async_multimodal_all_providers_including_inside_event_loop(
    tmp_path: Path,
    provider: str,
    api: str,
    expected_sync: str,
    expected_async: str,
    img_type: str,
) -> None:
    png_path = _write_png(tmp_path / "cam.png")
    client, sync_calls, async_calls = _make_stub_client(provider=provider, api=api)
    parts = [
        {"type": "text", "text": "Inspect frame"},
        {"type": "image_path", "path": str(png_path)},
    ]

    # Sync call works outside event loop
    out_sync = client.chat_json_with_images(system="sys", parts=parts)
    assert out_sync == {"ok": True, "mode": expected_sync}
    assert len(sync_calls) == 1

    # Sync call ALSO works inside an active event loop (proves it uses sync self.client, not asyncio.run)
    async def _run_both() -> tuple[dict[str, Any], dict[str, Any]]:
        s_res = client.chat_json_with_images(system="sys", parts=parts)
        a_res = await client.achat_json_with_images(system="sys", parts=parts)
        return s_res, a_res

    s_inside, a_res = asyncio.run(_run_both())
    assert s_inside == {"ok": True, "mode": expected_sync}
    assert a_res == {"ok": True, "mode": expected_async}
    assert len(sync_calls) == 2
    assert len(async_calls) == 1

    # Verify image block schema per provider/API
    payload = async_calls[0]
    if api == "responses":
        content = payload["input"][0]["content"]
    elif api == "chat":
        content = payload["messages"][1]["content"]
    else:
        content = payload["messages"][0]["content"]
    assert any(block.get("type") == img_type for block in content)


def test_reporting_cn_html_and_pdf_smoke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from webapp.reporting_cn import analysis_core as cn_core
    from webapp.reporting_cn import gen_pdf as cn_pdf
    from webapp.reporting_cn import html as cn_html

    res_dir = tmp_path / "libero--direct_action--demo_model"
    res_dir.mkdir(parents=True)
    sample_analysis = {
        "results": [
            {
                "task_id": "libero__task1__ep01",
                "attempt_id": "1",
                "correct": False,
                "analysis_result": {
                    "embodied_cot_action_mismatch": {
                        "is_badcase": True,
                        "score": 0.9,
                        "details": {
                            "error_id": "embodied_cot_action_mismatch",
                            "name_en": "CoT-Action Parameter Mismatch",
                            "name_zh": "思维链与动作参数不一致",
                            "phase": "6 Embodied Control & Grounding",
                            "fault_side": "model",
                            "applicability": "applicable",
                            "detected": True,
                            "confidence": 0.95,
                            "severity": "critical_failure",
                            "issue_count": 1,
                            "evidence_steps": [3],
                            "evidence": ["Step 3 intended z=-20 but commanded z=-2."],
                            "reason": "Direct parameter transcription error.",
                        },
                    }
                },
            }
        ]
    }
    (res_dir / "analysis_results.json").write_text(json.dumps(sample_analysis, ensure_ascii=False), encoding="utf-8")

    _, stats, draft = cn_core.load_all([str(res_dir)], use_llm=False)
    html_out = cn_html.build_html(stats, draft, dict(cn_html.PAGE_META))
    assert "长程任务轨迹多维错误分析" in html_out
    assert "思维链与动作参数不一致" in html_out

    pdf_html = cn_pdf.render_html(stats, draft, dict(cn_pdf.REPORT_META), cn_pdf.DENSITY[0])
    assert "长程任务轨迹多维错误分析评测报告" in pdf_html
    assert "思维链与动作参数不一致" in pdf_html

    # Verify CLI accepts both a file path and an existing directory for --out without crashing
    out_file = tmp_path / "custom_out" / "my_report.html"
    monkeypatch.setattr(
        sys,
        "argv",
        ["trajectory-report-cn", "-d", str(res_dir), "-o", str(out_file), "--no-llm", "--no-pdf"],
    )
    cn_html.main()
    assert out_file.is_file()

    out_dir = tmp_path / "dir_out"
    out_dir.mkdir()
    monkeypatch.setattr(
        sys,
        "argv",
        ["trajectory-report-cn", "-d", str(res_dir), "-o", str(out_dir), "--no-llm", "--no-pdf"],
    )
    cn_html.main()
    assert (out_dir / "report.html").is_file()
