import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.models.lesson_schema import Slide, SlideVisual, VisualAsset
from app.services.visual_repair import apply_visual_action

READY = VisualAsset(status="ready", url="https://images.example/new.jpg", provider="unsplash")


def _slide():
    return Slide(title="Leaf", content="• x", order=1, imageQuery="leaf",
                 visual=SlideVisual(family="photo", query="leaf",
                                    asset=VisualAsset(status="ready", url="https://images.example/old.jpg")))


def test_remove_visual():
    slide = asyncio.run(apply_visual_action(_slide(), "remove"))
    assert slide.visual.asset.status == "skipped"
    assert slide.visual.asset.failureReason == "teacher_removed_visual"
    assert slide.imageQuery is None and slide.visualMetadata is None


def test_replace_resolves_new_query():
    async def fake_resolve(slide, subject="", force=False):
        assert force and slide.imageQuery == "green leaf sunlight"
        slide.visual.asset = READY
        return slide
    with patch("app.services.visual_repair.resolve_slide_visual", side_effect=fake_resolve):
        slide = asyncio.run(apply_visual_action(_slide(), "replace", query="green leaf sunlight"))
    assert slide.visual.asset.url.endswith("new.jpg")


def test_replace_requires_query_and_unknown_action_rejected():
    for action, kwargs in [("replace", {}), ("bogus", {})]:
        try:
            asyncio.run(apply_visual_action(_slide(), action, **kwargs))
            raise AssertionError("expected ValueError")
        except ValueError:
            pass
