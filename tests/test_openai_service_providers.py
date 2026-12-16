import asyncio
import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.openai_service import (
    _extract_json_payload,
    generate_completion,
    generate_json_completion,
    get_active_ai_settings,
    llm_request_context,
    stream_completion,
)


def test_extract_json_payload_accepts_markdown_fences():
    payload = _extract_json_payload(
        """```json
        {"status": "ok", "count": 2}
        ```"""
    )
    assert payload == {"status": "ok", "count": 2}


def test_default_provider_uses_agentrouter_deepseek_v41_flash(monkeypatch):
    monkeypatch.delenv("DEFAULT_AI_PROVIDER", raising=False)
    monkeypatch.delenv("AGENTROUTER_MODEL", raising=False)

    provider, model = get_active_ai_settings(json_mode=True)
    assert provider == "agentrouter"
    assert model == "deepseek-v4.1-flash"


def test_llm_request_context_overrides_default_provider(monkeypatch):
    monkeypatch.setenv("DEFAULT_AI_PROVIDER", "agentrouter")
    monkeypatch.setenv("AGENTROUTER_MODEL", "deepseek-v4.1-flash")

    with llm_request_context("google", "gemini-3.5-flash-lite"):
        provider, model = get_active_ai_settings(json_mode=True)
        assert provider == "google"
        assert model == "gemini-3.5-flash-lite"


def test_generate_json_completion_retries_agentrouter_when_truncated(monkeypatch):
    monkeypatch.setenv("DEFAULT_AI_PROVIDER", "agentrouter")
    monkeypatch.setenv("AGENTROUTER_MODEL", "deepseek-v4.1-flash")
    monkeypatch.setenv("AGENTROUTER_JSON_MAX_TOKENS", "4000")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    truncated = {
        "choices": [
            {
                "finish_reason": "length",
                "message": {"content": '{"slides": [{"title": "Intro"}'},
            }
        ]
    }
    completed = {
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"content": '{"slides": [{"title": "Intro"}]}'},
            }
        ]
    }

    with patch(
        "app.services.openai_service._post_agentrouter",
        new=AsyncMock(side_effect=[truncated, completed]),
    ) as mock_post:
        payload = asyncio.run(
            generate_json_completion(
                prompt="Return slides.",
                system_message="Return valid JSON.",
                max_tokens=1200,
            )
        )

    assert payload == {"slides": [{"title": "Intro"}]}
    assert mock_post.await_count == 2
    assert mock_post.await_args_list[0].args[0]["model"] == "deepseek-v4.1-flash"
    assert mock_post.await_args_list[1].args[0]["max_tokens"] > 1200


def test_generate_json_completion_falls_back_to_google_lightweight_models(monkeypatch):
    monkeypatch.setenv("DEFAULT_AI_PROVIDER", "agentrouter")
    monkeypatch.setenv("AGENTROUTER_MODEL", "deepseek-v4.1-flash")
    monkeypatch.setenv("GOOGLE_API_KEY", "test-google-key")
    monkeypatch.setenv("GOOGLE_FALLBACK_MODELS", "gemini-3.5-flash-lite,gemini-4-hydrogen")

    google_success = {
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"content": '{"slides": [{"title": "Fallback Slide"}]}'},
            }
        ]
    }

    with patch(
        "app.services.openai_service._post_agentrouter",
        new=AsyncMock(side_effect=RuntimeError("AgentRouter API error (503): overloaded")),
    ), patch(
        "app.services.openai_service._post_google",
        new=AsyncMock(side_effect=[RuntimeError("Google 429"), google_success]),
    ) as mock_google:
        payload = asyncio.run(
            generate_json_completion(
                prompt="Return slides.",
                system_message="Return valid JSON.",
                max_tokens=1200,
            )
        )

    assert payload == {"slides": [{"title": "Fallback Slide"}]}
    assert mock_google.await_count == 2
    assert mock_google.await_args_list[0].args[0]["model"] == "gemini-3.5-flash-lite"
    assert mock_google.await_args_list[1].args[0]["model"] == "gemini-4-hydrogen"


def test_generate_completion_falls_back_to_google_when_agentrouter_fails(monkeypatch):
    monkeypatch.setenv("DEFAULT_AI_PROVIDER", "agentrouter")
    monkeypatch.setenv("AGENTROUTER_MODEL", "deepseek-v4.1-flash")
    monkeypatch.setenv("GOOGLE_API_KEY", "test-google-key")
    monkeypatch.setenv("GOOGLE_FALLBACK_MODELS", "gemini-3.5-flash-lite")

    with patch(
        "app.services.openai_service._post_agentrouter",
        new=AsyncMock(side_effect=RuntimeError("AgentRouter down")),
    ), patch(
        "app.services.openai_service._post_google",
        new=AsyncMock(return_value={"choices": [{"message": {"content": "Gemini reply"}}]}),
    ) as mock_google:
        text = asyncio.run(generate_completion(prompt="Explain inertia."))

    assert text == "Gemini reply"
    assert mock_google.await_args_list[0].args[0]["model"] == "gemini-3.5-flash-lite"


def test_stream_completion_falls_back_to_google_before_first_chunk(monkeypatch):
    monkeypatch.setenv("DEFAULT_AI_PROVIDER", "agentrouter")
    monkeypatch.setenv("AGENTROUTER_MODEL", "deepseek-v4.1-flash")
    monkeypatch.setenv("GOOGLE_API_KEY", "test-google-key")
    monkeypatch.setenv("GOOGLE_FALLBACK_MODELS", "gemini-3.5-flash-lite")

    async def failing_stream(_payload):
        raise RuntimeError("AgentRouter stream error")
        yield ""  # pragma: no cover

    async def google_stream(_payload):
        yield '{"choices": [{"delta": {"content": "Hello "}}]}'
        yield '{"choices": [{"delta": {"content": "world"}}]}'

    async def collect():
        chunks = []
        async for chunk in stream_completion(prompt="Say hello"):
            chunks.append(chunk)
        return "".join(chunks)

    with patch("app.services.openai_service._stream_agentrouter", side_effect=failing_stream), patch(
        "app.services.openai_service._stream_google", side_effect=google_stream
    ):
        result = asyncio.run(collect())

    assert result == "Hello world"


def test_generate_json_completion_raises_clear_error_when_primary_and_fallback_fail(monkeypatch):
    monkeypatch.setenv("DEFAULT_AI_PROVIDER", "agentrouter")
    monkeypatch.setenv("AGENTROUTER_MODEL", "deepseek-v4.1-flash")
    monkeypatch.setenv("GOOGLE_API_KEY", "test-google-key")
    monkeypatch.setenv("GOOGLE_FALLBACK_MODELS", "gemini-3.5-flash-lite")

    with patch(
        "app.services.openai_service._post_agentrouter",
        new=AsyncMock(side_effect=RuntimeError("AgentRouter 503")),
    ), patch(
        "app.services.openai_service._post_google",
        new=AsyncMock(side_effect=RuntimeError("Google invalid key")),
    ):
        with pytest.raises(RuntimeError, match="agentrouter.*deepseek-v4.1-flash.*google.*gemini-3.5-flash-lite"):
            asyncio.run(generate_json_completion(prompt="Return slides."))
