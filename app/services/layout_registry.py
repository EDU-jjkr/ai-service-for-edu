from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LayoutSpec:
    roles: tuple[str, ...]
    content_modes: tuple[str, ...]
    required_blocks: tuple[str, ...]
    requires_visual_asset: bool = False
    visual_family: str | None = None
    max_blocks: int | None = None


DEFAULT_LAYOUTS: dict[str, LayoutSpec] = {
    "concept-focus": LayoutSpec(
        roles=("explain_core", "explain_deepen"),
        content_modes=("text_only", "equation", "image_support"),
        required_blocks=("headline",),
        max_blocks=6,
    ),
    "concept-with-image": LayoutSpec(
        roles=("hook", "explain_core"),
        content_modes=("image_support",),
        required_blocks=("headline",),
        requires_visual_asset=True,
        visual_family="editorial_image",
    ),
    "worked-example": LayoutSpec(
        roles=("worked_example",),
        content_modes=("comparison", "equation"),
        required_blocks=("headline", "steps"),
    ),
    "guided-practice": LayoutSpec(
        roles=("guided_practice",),
        content_modes=("question",),
        required_blocks=("question",),
    ),
    "independent-practice": LayoutSpec(
        roles=("independent_practice",),
        content_modes=("question",),
        required_blocks=("question",),
    ),
    "summary-grid": LayoutSpec(
        roles=("summary",),
        content_modes=("text_only",),
        required_blocks=("takeaway",),
    ),
}


LAYOUT_REGISTRY: dict[str, dict[str, LayoutSpec]] = {
    "default": DEFAULT_LAYOUTS,
}

# --- Phase 3: layout registry v2 (slots + text budgets) ---------------------
# Core layouts shared by PPTX renderer and frontend preview. Each layout is a
# constrained slot system: the model fills slots, it does not free-style.

@dataclass(frozen=True)
class LayoutV2:
    slots: tuple[str, ...]
    max_bullets: int
    max_chars_per_bullet: int
    visual_family: str | None = None


CORE_LAYOUTS_V2: dict[str, LayoutV2] = {
    "hero": LayoutV2(("headline", "visual", "caption"), 2, 90, "editorial_image"),
    "concept-image": LayoutV2(("headline", "bullets", "visual", "caption"), 4, 110, "editorial_image"),
    "concept-focus": LayoutV2(("headline", "lead", "bullets"), 5, 110),
    "diagram-focus": LayoutV2(("headline", "bullets", "visual", "caption"), 4, 100, "process_diagram"),
    "process": LayoutV2(("headline", "steps", "visual"), 6, 90, "process_diagram"),
    "comparison": LayoutV2(("headline", "left", "right", "visual"), 6, 90, "comparison_visual"),
    "chart-insight": LayoutV2(("headline", "bullets", "visual", "caption"), 4, 100, "annotated_chart"),
    "worked-example": LayoutV2(("headline", "steps", "visual"), 6, 110, "equation"),
    "guided-practice": LayoutV2(("headline", "question", "options"), 4, 120),
    "independent-practice": LayoutV2(("headline", "question", "options"), 4, 120),
    "summary-grid": LayoutV2(("headline", "takeaways"), 5, 100),
    "section": LayoutV2(("headline", "subtitle"), 1, 90),
}

# Legacy layout ids -> v2 core ids
LAYOUT_ALIASES = {"concept-with-image": "concept-image"}


def layout_v2(layout_id: str | None) -> LayoutV2:
    return CORE_LAYOUTS_V2.get(LAYOUT_ALIASES.get(layout_id or "", layout_id or ""), CORE_LAYOUTS_V2["concept-focus"])


def enforce_text_budget(slide, layout_id: str | None = None):
    """Keep on-slide text brief; overflow detail moves to speaker notes.

    Never shrinks fonts to unreadable sizes and never deletes teaching
    detail: excess bullets are appended to speakerNotes.
    """
    spec = layout_v2(layout_id or (slide.layoutCandidates[0] if slide.layoutCandidates else None))
    lines = [ln.strip() for ln in (slide.content or "").splitlines() if ln.strip()]
    bullets = [ln.lstrip("•-* ").strip() for ln in lines]
    kept, overflow = [], []
    for bullet in bullets:
        if len(kept) < spec.max_bullets:
            kept.append(bullet[: spec.max_chars_per_bullet])
            if len(bullet) > spec.max_chars_per_bullet:
                overflow.append(bullet)
        else:
            overflow.append(bullet)
    slide.content = "\n".join(f"• {b}" for b in kept)
    if overflow:
        note = "Detail moved from slide (text budget): " + " ".join(overflow)
        slide.speakerNotes = f"{slide.speakerNotes}\n{note}".strip() if slide.speakerNotes else note
    return slide


def choose_layout(candidates: list[str], previous: str | None = None) -> str:
    """Pick first candidate, avoiding immediate repetition when possible."""
    if not candidates:
        return "concept-focus"
    for candidate in candidates:
        if candidate != previous:
            return candidate
    return candidates[0]
