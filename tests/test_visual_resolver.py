import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["UNSPLASH_API_KEY"] = "test-key"
os.environ.pop("PEXELS_API_KEY", None)

import httpx

from app.models.lesson_schema import Slide, VisualMetadata
from app.services import visual_resolver as vr


def _slide(query="green leaf sunlight"):
    return Slide(
        title="Leaves capture sunlight",
        content="• Chlorophyll absorbs light",
        order=1,
        objective="Explain photosynthesis",
        imageQuery=query,
        visualMetadata=VisualMetadata(visualType="stock_photo", visualConfig={"imageQuery": query}),
    )


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=5.0)


def test_pick_best_scores_relevance_over_first_result():
    candidates = [
        {"url": "https://img.example/city.jpg", "altText": "city skyline night", "tags": ["city"], "width": 1600, "height": 900},
        {"url": "https://img.example/leaf.jpg", "altText": "green leaf sunlight", "tags": ["leaf", "sunlight"], "width": 1200, "height": 800},
    ]
    best = vr.pick_best(candidates, query="green leaf sunlight", title="Leaves capture sunlight")
    assert best["url"].endswith("leaf.jpg")


def test_resolve_stores_provider_url_and_attribution():
    vr._cache.clear()

    def handler(request):
        return httpx.Response(200, json={"results": [
            {"id": "a", "urls": {"regular": "https://img.example/city.jpg"}, "alt_description": "city",
             "width": 1600, "height": 900, "user": {"name": "A", "links": {"html": "https://u.example/a"}}, "tags": []},
            {"id": "b", "urls": {"regular": "https://img.example/leaf.jpg"}, "alt_description": "green leaf sunlight",
             "width": 1400, "height": 900, "user": {"name": "Bee", "links": {"html": "https://u.example/bee"}},
             "tags": [{"title": "leaf"}]},
        ]})

    slide = _slide()

    async def run():
        async with _client(handler) as client:
            await vr.resolve_slide_visual(slide, subject="Biology", client=client)

    asyncio.run(run())
    assert slide.visual.asset.status == "ready"
    assert slide.visual.asset.url == "https://img.example/leaf.jpg"
    assert slide.visual.asset.provider == "unsplash"
    assert "Bee" in slide.visual.asset.attribution
    assert slide.imageUrl == "https://img.example/leaf.jpg"


def test_resolve_failure_records_reason_not_exception():
    vr._cache.clear()

    def handler(request):
        return httpx.Response(429, json={})

    slide = _slide("volcano eruption lava")

    async def run():
        async with _client(handler) as client:
            await vr.resolve_slide_visual(slide, subject="Geography", client=client)

    asyncio.run(run())
    assert slide.visual.asset.status == "failed"
    assert "rate_limited" in slide.visual.asset.failureReason


def test_simplify_query():
    assert vr.simplify_query("the green leaf in bright sunlight") == "green leaf bright"
