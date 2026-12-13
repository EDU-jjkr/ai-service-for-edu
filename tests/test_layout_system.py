import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.models.lesson_schema import ContentMode, PedagogicalRole, Slide
from app.services.layout_registry import CORE_LAYOUTS_V2, choose_layout, enforce_text_budget, layout_v2
from app.services.visual_policy import allowed_visual_families_for_slide, classify_concept_type


def test_core_layouts_have_slots_and_budgets():
    for layout_id in ["hero", "concept-image", "diagram-focus", "process", "comparison",
                      "chart-insight", "worked-example", "summary-grid", "section"]:
        spec = CORE_LAYOUTS_V2[layout_id]
        assert spec.slots and spec.max_bullets > 0 and spec.max_chars_per_bullet > 0


def test_text_budget_moves_overflow_to_speaker_notes():
    slide = Slide(title="T", order=1, layoutCandidates=["concept-image"],
                  content="\n".join(f"• point {i}" for i in range(8)),
                  speakerNotes="Intro note.")
    enforce_text_budget(slide)
    assert len(slide.content.splitlines()) == 4
    assert "point 7" in slide.speakerNotes
    assert "Intro note." in slide.speakerNotes


def test_choose_layout_avoids_repetition():
    assert choose_layout(["concept-focus", "concept-image"], previous="concept-focus") == "concept-image"
    assert choose_layout([], previous=None) == "concept-focus"
    assert layout_v2("concept-with-image") is CORE_LAYOUTS_V2["concept-image"]


def test_policy_routes_to_renderable_families():
    slide = Slide(title="Explain", order=1, content="• x",
                  pedagogicalRole=PedagogicalRole.EXPLAIN_CORE, contentMode=ContentMode.TEXT_ONLY)
    families = allowed_visual_families_for_slide(slide, classify_concept_type(slide))
    assert "labeled_explainer" not in families
    assert families  # routing guidance, not rejection
