import asyncio
import sys
from io import BytesIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from app.models.lesson_schema import (
    LearningStructure,
    LessonDeck,
    LessonMetadata,
    Slide,
    SlideType,
    VisualMetadata,
)
from app.services.layout_selector import can_render_image_slide
from app.services.pptx_renderer import PPTXRenderer


def _png_bytes():
    buf = BytesIO()
    Image.new("RGB", (800, 600), color=(20, 120, 90)).save(buf, format="PNG")
    buf.seek(0)
    return buf


def _deck(slide):
    return LessonDeck(
        meta=LessonMetadata(topic="Photosynthesis", subject="Biology", grade="7"),
        structure=LearningStructure(learning_objectives=[], vocabulary=[]),
        slides=[slide],
    )


def _picture_count(pptx_bytes):
    prs = Presentation(pptx_bytes)
    return sum(
        1
        for slide in prs.slides
        for shape in slide.shapes
        if shape.shape_type == MSO_SHAPE_TYPE.PICTURE
    )


def _render(slide, fetch_result):
    renderer = PPTXRenderer()

    async def fake_fetch(query, orientation="landscape", subject=""):
        return fetch_result

    renderer.stock_photo_service.fetch_image = fake_fetch
    return asyncio.run(renderer.render_lesson_deck(_deck(slide)))


def test_canonical_stock_photo_slide_can_render_image():
    slide = Slide(
        title="Leaves capture sunlight",
        content="• Chlorophyll absorbs light\n• Oxygen is released",
        order=1,
        slideType=SlideType.CONCEPT,
        imageQuery="green leaf sunlight",
        visualMetadata=VisualMetadata(
            visualType="stock_photo",
            visualConfig={"imageQuery": "green leaf sunlight"},
            generatedBy="unsplash",
        ),
    )
    assert can_render_image_slide(slide) is True


def test_legacy_image_query_only_slide_can_render_image():
    slide = Slide(
        title="Leaves capture sunlight",
        content="• Chlorophyll absorbs light",
        order=1,
        imageQuery="green leaf sunlight",
        visualMetadata=None,
    )
    assert can_render_image_slide(slide) is True


def test_chart_slide_is_not_an_image_slide():
    slide = Slide(
        title="Growth",
        content="• Data",
        order=1,
        imageQuery="green leaf sunlight",
        visualMetadata=VisualMetadata(visualType="chart", visualConfig={}),
    )
    assert can_render_image_slide(slide) is False


def test_stock_photo_slide_lands_picture_in_pptx():
    slide = Slide(
        title="Leaves capture sunlight",
        content="• Chlorophyll absorbs light\n• Oxygen is released",
        order=1,
        slideType=SlideType.CONCEPT,
        imageQuery="green leaf sunlight",
        visualMetadata=VisualMetadata(
            visualType="stock_photo",
            visualConfig={"imageQuery": "green leaf sunlight"},
            generatedBy="unsplash",
        ),
    )
    out = _render(slide, (_png_bytes(), "Photo by Test on Unsplash"))
    assert _picture_count(out) >= 1


def test_failed_fetch_falls_back_without_picture():
    slide = Slide(
        title="Leaves capture sunlight",
        content="• Chlorophyll absorbs light",
        order=1,
        imageQuery="green leaf sunlight",
        visualMetadata=VisualMetadata(
            visualType="stock_photo",
            visualConfig={"imageQuery": "green leaf sunlight"},
        ),
    )
    out = _render(slide, (None, None))
    assert _picture_count(out) == 0
