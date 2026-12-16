"""Per-slide visual repair actions (Phase 4).

Actions: replace (new query), regenerate (same spec, bypass cache),
remove (teacher removed visual), switch (family photo/none).
All actions go through the Phase 1 resolver so preview/PPTX stay identical.
"""

from __future__ import annotations

from app.models.lesson_schema import Slide, SlideVisual, VisualAsset, VisualMetadata
from app.services.visual_resolver import resolve_slide_visual

ACTIONS = {"replace", "regenerate", "remove", "switch"}


async def apply_visual_action(
    slide: Slide,
    action: str,
    query: str | None = None,
    family: str | None = None,
    subject: str = "",
) -> Slide:
    if action not in ACTIONS:
        raise ValueError(f"Unknown visual action: {action}")

    if action == "remove" or (action == "switch" and family == "none"):
        slide.visual = SlideVisual(
            family="none",
            asset=VisualAsset(status="skipped", failureReason="teacher_removed_visual"),
        )
        slide.imageQuery = None
        slide.visualMetadata = None
        return slide

    if action == "replace":
        if not query or not query.strip():
            raise ValueError("replace requires a non-empty query")
        slide.imageQuery = query.strip()
        slide.visual = SlideVisual(family="photo", query=query.strip(), asset=VisualAsset(status="pending"))
        slide.visualMetadata = VisualMetadata(
            visualType="stock_photo",
            visualConfig={"imageQuery": query.strip()},
            generatedBy="unsplash",
            confidence=80,
        )
        return await resolve_slide_visual(slide, subject=subject, force=True)

    if action == "switch" and family == "photo":
        slide.visual = SlideVisual(
            family="photo", query=slide.imageQuery or slide.title,
            asset=VisualAsset(status="pending"),
        )
        return await resolve_slide_visual(slide, subject=subject, force=True)

    # regenerate: same spec, fresh provider pick
    if slide.visual is None and not slide.imageQuery:
        slide.visual = SlideVisual(family="photo", query=slide.title, asset=VisualAsset(status="pending"))
    elif slide.visual is not None:
        slide.visual.asset = VisualAsset(status="pending")
    return await resolve_slide_visual(slide, subject=subject, force=True)
