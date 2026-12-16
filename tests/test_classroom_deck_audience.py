import asyncio
import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("OPENAI_API_KEY", "test-key")

from app.agents.deck_agents import ContentAgent
from app.services.deck_schema_builder import build_structured_slides_from_plan
from app.services.lesson_narrative_planner import build_lesson_narrative_plan
from app.services.prompt_stack import build_slide_author_prompt


def test_structured_slide_goals_do_not_use_teacher_directive_phrasing():
    plan = build_lesson_narrative_plan(
        topic="Motion in One Dimension",
        subject="Physics",
        grade_level="9",
        chapter=None,
        additional_instructions=None,
    )
    slides = build_structured_slides_from_plan(plan, subject="Physics", grade_level="9")

    assert slides
    for slide in slides:
        assert slide.instructionalGoal
        assert not slide.instructionalGoal.lower().startswith("help students")


def test_slide_author_prompt_enforces_student_slide_and_teacher_notes_separation():
    bundle = build_slide_author_prompt(
        topic="Motion in One Dimension",
        subject="Physics",
        grade_level="9",
        pedagogical_role="hook",
        instructional_goal="Why Motion in One Dimension matters in everyday life",
    )
    assert "AUDIENCE SEPARATION" in bundle.system_prompt
    assert "speakerNotes" in bundle.system_prompt


def test_content_agent_requests_student_facing_headline_and_separates_speaker_notes():
    captured = {}

    async def fake_json_completion(prompt, system_message, max_tokens=1200, temperature=0.7):
        captured["prompt"] = prompt
        captured["system_message"] = system_message
        return {
            "headline": "How do we describe an object moving along a straight road?",
            "content": "• Position tells us where an object is relative to a reference point.\n• Speed measures how fast position changes.",
            "speakerNotes": "Ask students to compare walking to school vs a train on a straight track. Watch for speed vs velocity confusion.",
            "visualSpec": {"type": "none"},
        }

    with patch("app.agents.deck_agents.generate_json_completion", new=AsyncMock(side_effect=fake_json_completion)):
        slides = asyncio.run(
            ContentAgent.generate_all_slides_parallel(
                outline=[
                    {
                        "title": "Why Motion in One Dimension Matters",
                        "slideType": "INTRODUCTION",
                        "bloom_level": "REMEMBER",
                        "objective": "Describe straight-line motion",
                    }
                ],
                subject="Physics",
                grade_level="9",
            )
        )

    assert "CLASSROOM PRESENTATION RULE" in captured["system_message"]
    assert slides[0]["headline"] == "How do we describe an object moving along a straight road?"
    assert "Ask students" in slides[0]["speakerNotes"]
