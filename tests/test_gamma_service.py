import asyncio
import shutil
import sys
import tempfile
import unittest
import zipfile
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient
from pptx import Presentation

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.main import app
from app.models.lesson_schema import (
    BloomLevel,
    DeckGenerateRequest,
    LearningObjective,
    LearningStructure,
    LessonDeck,
    LessonMetadata,
    Slide,
    SlideType,
)
from app.services.gamma_service import (
    GAMMA_MAX_SLIDES,
    derive_gamma_embed_url,
    extract_slides_from_pptx_bytes,
    generate_gamma_deck,
    resolve_gamma_slide_count,
    save_gamma_png_archive,
)
from app.services.prompt_stack import (
    build_gamma_deck_input_prompt,
    build_lesson_planner_prompt,
)


def _build_sample_png_zip(slide_count: int) -> bytes:
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        # Deliberately write out of numerical order to verify natural integer sorting (2 before 10)
        for i in reversed(range(1, slide_count + 1)):
            zf.writestr(f"{i}_Slide_{i}.png", b"\x89PNG\r\n\x1a\n" + f"slide-{i}".encode())
    return buf.getvalue()


def _build_sample_pptx(slide_count: int) -> bytes:
    prs = Presentation()
    layout = prs.slide_layouts[1]
    for i in range(1, slide_count + 1):
        slide = prs.slides.add_slide(layout)
        slide.shapes.title.text = f"Slide {i}: Motion Concept"
        body = slide.placeholders[1].text_frame
        body.text = f"Core takeaway {i}"
        p = body.add_paragraph()
        p.text = f"Worked example {i}"
        notes_slide = slide.notes_slide
        notes_slide.notes_text_frame.text = f"Teacher cue for slide {i}"
    buf = BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _sample_gamma_deck() -> LessonDeck:
    return LessonDeck(
        meta=LessonMetadata(
            topic="Kinematics",
            grade="9",
            subject="Physics",
            standards=[],
            theme="default",
            pedagogical_model="I_DO_WE_DO_YOU_DO",
            pedagogical_flow="EXPLAIN_EXPLORE_EVALUATE",
            engine="gamma",
            gammaId="g-123",
            gammaUrl="https://gamma.app/docs/kinematics-g-123",
            gammaEmbedUrl="https://gamma.app/embed/kinematics-g-123",
            exportUrl="https://assets.gamma.app/export/kinematics.pptx",
        ),
        structure=LearningStructure(
            learning_objectives=[
                LearningObjective(objective="Understand motion", bloom_level=BloomLevel.UNDERSTAND)
            ],
            vocabulary=[],
            prerequisites=[],
            bloom_progression=[BloomLevel.REMEMBER, BloomLevel.UNDERSTAND],
        ),
        slides=[
            Slide(
                title="Kinematics Hook",
                content="• Motion compares position change over time.",
                order=1,
                slideType=SlideType.INTRODUCTION,
                bloom_level=BloomLevel.REMEMBER,
                objective="Define position and motion",
                speakerNotes="Ask students for an everyday example of velocity.",
            ),
            Slide(
                title="Velocity Formula",
                content="• v = displacement / time",
                order=2,
                slideType=SlideType.CONCEPT,
                bloom_level=BloomLevel.UNDERSTAND,
                objective="Apply velocity equation",
                speakerNotes="Highlight units m/s.",
            ),
        ],
    )


class GammaServiceTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_resolve_gamma_slide_count_caps_at_ten(self):
        self.assertEqual(GAMMA_MAX_SLIDES, 10)
        self.assertEqual(resolve_gamma_slide_count(None), 10)
        self.assertEqual(resolve_gamma_slide_count(0), 10)
        self.assertEqual(resolve_gamma_slide_count(-4), 10)
        self.assertEqual(resolve_gamma_slide_count(6), 6)
        self.assertEqual(resolve_gamma_slide_count(10), 10)
        self.assertEqual(resolve_gamma_slide_count(16), 10)
        self.assertEqual(resolve_gamma_slide_count(25), 10)

    def test_build_gamma_deck_input_prompt_reuses_core_planner_prompt(self):
        core_bundle = build_lesson_planner_prompt(
            topic="Newton's Second Law",
            subject="Physics",
            grade_level="10",
            chapter="Force and Motion",
            pedagogy_flow="EXPLAIN_EXPLORE_EVALUATE",
            additional_instructions="Focus on free-body diagrams.",
        )
        input_text, extra_instructions = build_gamma_deck_input_prompt(
            topic="Newton's Second Law",
            subject="Physics",
            grade_level="10",
            chapter="Force and Motion",
            pedagogy_flow="EXPLAIN_EXPLORE_EVALUATE",
            additional_instructions="Focus on free-body diagrams.",
            num_slides=16,
        )
        self.assertIn(core_bundle.system_prompt, input_text)
        self.assertIn(core_bundle.user_prompt, input_text)
        self.assertIn("at most 10 slides", input_text)
        self.assertIn("Strictly generate no more than 10 cards/slides", extra_instructions)
        self.assertIn("Focus on free-body diagrams.", extra_instructions)

    def test_derive_gamma_embed_url(self):
        self.assertEqual(
            derive_gamma_embed_url("https://gamma.app/docs/waves-abc123", "abc123"),
            "https://gamma.app/embed/waves-abc123",
        )
        self.assertEqual(
            derive_gamma_embed_url(None, "abc123"),
            "https://gamma.app/embed/abc123",
        )

    def test_extract_slides_from_pptx_bytes_enforces_ten_slide_cap(self):
        pptx_bytes = _build_sample_pptx(12)
        slides = extract_slides_from_pptx_bytes(pptx_bytes, max_slides=GAMMA_MAX_SLIDES)
        self.assertEqual(len(slides), 10)
        self.assertEqual(slides[0].title, "Slide 1: Motion Concept")
        self.assertIn("Core takeaway 1", slides[0].content)
        self.assertIn("Worked example 1", slides[0].content)
        self.assertEqual(slides[0].speakerNotes, "Teacher cue for slide 1")
        self.assertEqual(slides[-1].order, 10)

    def test_generate_gamma_deck_posts_core_prompt_and_polls(self):
        pptx_bytes = _build_sample_pptx(11)
        png_zip_bytes = _build_sample_png_zip(10)
        captured_posts = []

        post_gen_resp = MagicMock()
        post_gen_resp.status_code = 201
        post_gen_resp.json.return_value = {"generationId": "gen-999"}

        post_export_resp = MagicMock()
        post_export_resp.status_code = 200
        post_export_resp.json.return_value = {"exportId": "exp-png-1"}

        status_resp = MagicMock()
        status_resp.status_code = 200
        status_resp.json.return_value = {
            "status": "completed",
            "gammaId": "gamma-xyz",
            "gammaUrl": "https://gamma.app/docs/kinematics-gamma-xyz",
            "exportUrl": "https://assets.gamma.app/kinematics.pptx",
        }

        export_status_resp = MagicMock()
        export_status_resp.status_code = 200
        export_status_resp.json.return_value = {
            "status": "completed",
            "exportUrl": "https://assets.gamma.app/kinematics-png.zip",
        }

        pptx_resp = MagicMock()
        pptx_resp.status_code = 200
        pptx_resp.content = pptx_bytes

        png_zip_resp = MagicMock()
        png_zip_resp.status_code = 200
        png_zip_resp.content = png_zip_bytes

        async def fake_post(url, headers=None, json=None):
            captured_posts.append((url, headers, json))
            if url.endswith("/export"):
                return post_export_resp
            return post_gen_resp

        async def fake_get(url, headers=None, follow_redirects=False):
            if url.endswith("/generations/gen-999"):
                return status_resp
            if url.endswith("/exports/exp-png-1"):
                return export_status_resp
            if url.endswith("kinematics-png.zip"):
                return png_zip_resp
            return pptx_resp

        fake_client = MagicMock()
        fake_client.post = AsyncMock(side_effect=fake_post)
        fake_client.get = AsyncMock(side_effect=fake_get)
        fake_cm = MagicMock()
        fake_cm.__aenter__ = AsyncMock(return_value=fake_client)
        fake_cm.__aexit__ = AsyncMock(return_value=None)

        req = DeckGenerateRequest(
            topic="Kinematics",
            subject="Physics",
            gradeLevel="9",
            chapter="Motion",
            numSlides=16,
            engine="gamma",
            theme="blueprint",
            additionalInstructions="Use velocity-time graphs",
        )

        temp_dir = Path(tempfile.mkdtemp())
        try:
            with patch.dict("os.environ", {"GAMMA_API_KEY": "test-gamma-key", "GAMMA_MAX_SLIDES": "10"}):
                with patch("app.services.gamma_service.GAMMA_ASSETS_DIR", temp_dir):
                    with patch("app.routers.deck.GAMMA_ASSETS_DIR", temp_dir):
                        with patch("app.services.gamma_service.httpx.AsyncClient", return_value=fake_cm):
                            deck = asyncio.run(generate_gamma_deck(req))

                        asset_resp = self.client.get("/api/deck/gamma-assets/gamma-xyz/slide_02.png")
                        self.assertEqual(asset_resp.status_code, 200)
                        self.assertEqual(asset_resp.headers["content-type"], "image/png")
                        self.assertIn(b"slide-2", asset_resp.content)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

        self.assertEqual(len(captured_posts), 2)
        post_url, post_headers, post_json = captured_posts[0]
        self.assertTrue(post_url.endswith("/generations"))
        self.assertEqual(post_headers["X-API-KEY"], "test-gamma-key")
        self.assertEqual(post_json["numCards"], 10)
        self.assertEqual(post_json["exportAs"], "pptx")
        self.assertEqual(post_json["sharingOptions"], {"externalAccess": "view"})
        self.assertEqual(post_json["themeId"], "icebreaker")
        self.assertIn("Kinematics", post_json["inputText"])
        self.assertIn("Use velocity-time graphs", post_json["additionalInstructions"])

        export_url_call, _, export_json = captured_posts[1]
        self.assertTrue(export_url_call.endswith("/gammas/gamma-xyz/export"))
        self.assertEqual(export_json, {"exportAs": "png"})

        self.assertEqual(deck.meta.engine, "gamma")
        self.assertEqual(deck.meta.gammaId, "gamma-xyz")
        self.assertEqual(deck.meta.gammaEmbedUrl, "https://gamma.app/embed/kinematics-gamma-xyz")
        self.assertEqual(len(deck.slides), 10)
        self.assertEqual(len(deck.meta.gammaSlideImages), 10)
        self.assertEqual(deck.slides[0].gammaImageUrl, "/ai/gamma-assets/gamma-xyz/slide_01.png")
        self.assertEqual(deck.slides[9].gammaImageUrl, "/ai/gamma-assets/gamma-xyz/slide_10.png")

    def test_save_gamma_png_archive_sorts_naturally_before_ten(self):
        temp_dir = Path(tempfile.mkdtemp())
        try:
            with patch("app.services.gamma_service.GAMMA_ASSETS_DIR", temp_dir):
                urls = save_gamma_png_archive("gamma-order-test", _build_sample_png_zip(12))
            self.assertEqual(len(urls), 10)
            self.assertEqual(urls[1], "/ai/gamma-assets/gamma-order-test/slide_02.png")
            self.assertEqual(urls[9], "/ai/gamma-assets/gamma-order-test/slide_10.png")
            self.assertIn(b"slide-2", (temp_dir / "gamma-order-test" / "slide_02.png").read_bytes())
            self.assertIn(b"slide-10", (temp_dir / "gamma-order-test" / "slide_10.png").read_bytes())
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_router_routes_advanced_and_gamma_to_gamma_service(self):
        sample_deck = _sample_gamma_deck()
        payload = {
            "topics": ["Kinematics"],
            "subject": "Physics",
            "gradeLevel": "9",
            "numSlides": 16,
            "engine": "advanced",
        }
        with patch(
            "app.routers.deck.generate_gamma_deck",
            new=AsyncMock(return_value=sample_deck),
        ) as mock_gamma, patch(
            "app.routers.deck._generate_planned_lesson_deck",
            new=AsyncMock(),
        ) as mock_core:
            resp = self.client.post("/api/deck/generate-complete", json=payload)

        self.assertEqual(resp.status_code, 200, resp.text)
        mock_gamma.assert_awaited_once()
        mock_core.assert_not_awaited()
        body = resp.json()
        self.assertEqual(body["meta"]["engine"], "gamma")
        self.assertEqual(body["meta"]["gammaId"], "g-123")
        self.assertEqual(body["meta"]["exportUrl"], "https://assets.gamma.app/export/kinematics.pptx")

    def test_router_keeps_core_default_when_engine_core_or_omitted(self):
        sample_core_deck = _sample_gamma_deck()
        sample_core_deck.meta.engine = "core"
        sample_core_deck.meta.gammaId = None
        payload = {
            "topics": ["Kinematics"],
            "subject": "Physics",
            "gradeLevel": "9",
            "structuredFormat": True,
            "engine": "core",
        }
        with patch(
            "app.routers.deck.generate_gamma_deck",
            new=AsyncMock(),
        ) as mock_gamma, patch(
            "app.routers.deck._generate_planned_lesson_deck",
            new=AsyncMock(return_value=sample_core_deck),
        ) as mock_core:
            resp = self.client.post("/api/deck/generate-deck", json=payload)

        self.assertEqual(resp.status_code, 200, resp.text)
        mock_core.assert_awaited_once()
        mock_gamma.assert_not_awaited()
        body = resp.json()
        self.assertEqual(body["lesson"]["meta"]["engine"], "core")


if __name__ == "__main__":
    unittest.main()
