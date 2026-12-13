"""AI illustration provider behind the visual resolver (Phase 5).

DISABLED by default. Enabled only when ENABLE_AI_ILLUSTRATIONS=true AND
AI_ILLUSTRATION_API_KEY is set, with a per-deck cap
(AI_ILLUSTRATION_MAX_PER_DECK, default 3). Used only when stock resolution
failed (low relevance / no candidates) — never as the default picture path,
because educational correctness matters more than generated polish.

Generated assets are provider URLs (OpenAI Images). Durable storage for
generated files remains a deferred decision; see phase-5-changes.md.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass

import httpx

from app.models.lesson_schema import Slide, VisualAsset

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class IllustrationConfig:
    enabled: bool
    api_key: str | None
    model: str
    max_per_deck: int

    @classmethod
    def from_env(cls) -> "IllustrationConfig":
        return cls(
            enabled=os.getenv("ENABLE_AI_ILLUSTRATIONS", "false").lower() == "true",
            api_key=os.getenv("AI_ILLUSTRATION_API_KEY") or None,
            model=os.getenv("AI_ILLUSTRATION_MODEL", "gpt-image-1"),
            max_per_deck=max(0, int(os.getenv("AI_ILLUSTRATION_MAX_PER_DECK", "3"))),
        )

    @property
    def active(self) -> bool:
        return self.enabled and bool(self.api_key) and self.max_per_deck > 0


def build_illustration_prompt(slide: Slide, image_style: str | None = None) -> str:
    scene = (slide.visual.query if slide.visual and slide.visual.query else None) or slide.title
    style = image_style or "bright, clean educational illustration, consistent warm palette"
    return (
        f"{style}. Scene: {scene}. "
        "Educational, age-appropriate, single clear subject, generous empty space. "
        "No text, no labels, no letters, no numbers, no watermark, no logo."
    )


async def generate_illustration(
    slide: Slide,
    config: IllustrationConfig,
    image_style: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> VisualAsset:
    """Generate one illustration. Caller enforces the per-deck cap."""
    if not config.active:
        return VisualAsset(status="skipped", failureReason="ai_illustrations_disabled")
    prompt = build_illustration_prompt(slide, image_style)
    owns_client = client is None
    client = client or httpx.AsyncClient(timeout=60.0)
    try:
        response = await client.post(
            "https://api.openai.com/v1/images/generations",
            headers={"Authorization": f"Bearer {config.api_key}"},
            json={"model": config.model, "prompt": prompt, "n": 1, "size": "1536x1024"},
        )
        response.raise_for_status()
        data = response.json().get("data") or []
        url = data[0].get("url") if data else None
        if not url:
            logger.warning("ai illustration returned no url slide=%r", slide.title)
            return VisualAsset(status="failed", provider="generated",
                               failureReason="provider_returned_no_url")
        logger.info(
            "ai illustration generated slide=%r model=%s prompt_chars=%d",
            slide.title, config.model, len(prompt),
        )
        return VisualAsset(status="ready", url=url, provider="generated",
                           attribution="AI-generated illustration")
    except Exception as exc:  # fallback to stock/text is caller's job
        logger.warning("ai illustration failed slide=%r error=%s", slide.title, exc)
        return VisualAsset(status="failed", provider="generated",
                           failureReason=f"generation_failed: {type(exc).__name__}")
    finally:
        if owns_client:
            await client.aclose()
