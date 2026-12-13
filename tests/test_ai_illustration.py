import asyncio
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.models.lesson_schema import Slide, SlideVisual
from app.services.ai_illustration import (
    IllustrationConfig, build_illustration_prompt, generate_illustration,
)


def _slide():
    return Slide(title="Water cycle", content="• x", order=1,
                 visual=SlideVisual(family="photo", query="water cycle diagram scene"))


def test_disabled_by_default(monkeypatch):
    monkeypatch.delenv("ENABLE_AI_ILLUSTRATIONS", raising=False)
    monkeypatch.delenv("AI_ILLUSTRATION_API_KEY", raising=False)
    config = IllustrationConfig.from_env()
    assert not config.active
    asset = asyncio.run(generate_illustration(_slide(), config))
    assert asset.status == "skipped"
    assert asset.failureReason == "ai_illustrations_disabled"


def test_prompt_has_style_and_no_text_rule():
    prompt = build_illustration_prompt(_slide(), "flat vector, teal palette")
    assert "flat vector, teal palette" in prompt
    assert "No text" in prompt and "no watermark" in prompt


def test_mock_provider_success_and_failure():
    config = IllustrationConfig(enabled=True, api_key="test-key", model="mock", max_per_deck=2)

    def ok(request):
        return httpx.Response(200, json={"data": [{"url": "https://images.example/gen.png"}]})

    async def run(handler):
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await generate_illustration(_slide(), config, client=client)

    asset = asyncio.run(run(ok))
    assert asset.status == "ready" and asset.provider == "generated"

    def boom(request):
        return httpx.Response(500, json={"error": "nope"})

    asset = asyncio.run(run(boom))
    assert asset.status == "failed"
