import asyncio
import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("OPENAI_API_KEY", "test-key")

from app.agents.deck_agents import ContentAgent, OutlinerAgent
from app.main import app


def test_outliner_raises_instead_of_returning_fake_outline_on_error():
    with patch(
        "app.agents.deck_agents.generate_json_completion",
        new=AsyncMock(side_effect=Exception("OpenAI API error: 401 invalid_api_key")),
    ):
        with pytest.raises(RuntimeError, match="Failed to generate lesson outline"):
            asyncio.run(
                OutlinerAgent.create_outline(
                    topic="Motion in One Dimension",
                    subject="Physics",
                    grade_level="9",
                )
            )


def test_outliner_raises_when_ai_returns_empty_slides():
    with patch(
        "app.agents.deck_agents.generate_json_completion",
        new=AsyncMock(return_value={"slides": []}),
    ):
        with pytest.raises(RuntimeError, match="empty lesson outline"):
            asyncio.run(
                OutlinerAgent.create_outline(
                    topic="Motion in One Dimension",
                    subject="Physics",
                    grade_level="9",
                )
            )


def test_content_agent_raises_instead_of_placeholder_when_slide_generation_fails():
    outline = [
        {
            "title": "Why Motion in One Dimension Matters",
            "slideType": "INTRODUCTION",
            "bloom_level": "REMEMBER",
            "objective": "Introduce motion",
        }
    ]
    with patch(
        "app.agents.deck_agents.generate_json_completion",
        new=AsyncMock(side_effect=Exception("OpenAI API error: 429 rate limit")),
    ):
        with pytest.raises(RuntimeError, match="Slide content generation failed"):
            asyncio.run(
                ContentAgent.generate_all_slides_parallel(
                    outline=outline,
                    subject="Physics",
                    grade_level="9",
                )
            )


def test_content_agent_raises_when_slide_content_is_empty():
    outline = [
        {
            "title": "Why Motion in One Dimension Matters",
            "slideType": "INTRODUCTION",
            "bloom_level": "REMEMBER",
            "objective": "Introduce motion",
        }
    ]
    with patch(
        "app.agents.deck_agents.generate_json_completion",
        new=AsyncMock(return_value={"content": "   ", "speakerNotes": "", "visualSpec": {"type": "none"}}),
    ):
        with pytest.raises(RuntimeError, match="returned empty content"):
            asyncio.run(
                ContentAgent.generate_all_slides_parallel(
                    outline=outline,
                    subject="Physics",
                    grade_level="9",
                )
            )


def test_generate_complete_returns_500_with_detail_instead_of_fake_deck():
    client = TestClient(app)
    with patch(
        "app.agents.deck_agents.generate_json_completion",
        new=AsyncMock(side_effect=Exception("OpenAI API error: upstream timeout")),
    ):
        response = client.post(
            "/api/deck/generate-complete",
            json={
                "topics": ["Motion in One Dimension"],
                "subject": "Physics",
                "gradeLevel": "9",
                "structuredFormat": True,
                "theme": "default",
            },
        )

    assert response.status_code == 500
    body = response.json()
    assert "upstream timeout" in body["detail"]
