"""Server-side visual resolver (Phase 1).

Resolves a slide's picture ONCE, server-side, and stores the provider URL +
attribution on ``slide.visual.asset`` so preview and PPTX show the identical
asset. No new storage infra: Phase 1 stores provider URLs only.

Stock search fetches multiple candidates, scores them against the slide,
retries once with a simplified query, caches by normalized query+subject,
and records an explicit failure status/reason instead of failing silently.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from typing import Any, Optional

import httpx

from app.models.lesson_schema import Slide, SlideVisual, VisualAsset
from app.services.layout_selector import can_render_image_slide

logger = logging.getLogger(__name__)

WEAK_QUERY_MARKERS = (
    "students studying", "classroom", "teacher teaching",
    "school classroom", "math classroom", "physics classroom",
    "generic classroom",
)
STOPWORDS = {"the", "a", "an", "of", "in", "on", "with", "and", "for", "to", "by"}

_cache: dict[str, VisualAsset] = {}


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if w not in STOPWORDS and len(w) > 2}


def simplify_query(query: str) -> str:
    words = [w for w in re.findall(r"[A-Za-z0-9]+", query or "") if w.lower() not in STOPWORDS]
    return " ".join(words[:3])


def score_candidate(candidate: dict[str, Any], *, query: str, title: str, objective: str = "") -> float:
    """Relevance score: alt/tag overlap dominates; resolution/aspect are tie-breakers."""
    wanted = _tokens(query) | _tokens(title) | _tokens(objective)
    haystack = _tokens(candidate.get("altText") or "") | _tokens(" ".join(candidate.get("tags") or []))
    overlap = len(wanted & haystack)
    score = overlap * 10.0
    width, height = candidate.get("width") or 0, candidate.get("height") or 0
    if width and height:
        if width >= 1200:
            score += 3
        elif width >= 800:
            score += 1.5
        ratio = width / height
        if 1.2 <= ratio <= 2.0:  # landscape-ish fits the image slot
            score += 2
        elif ratio < 0.9:
            score -= 3
    if not candidate.get("url"):
        score -= 100
    return score


def pick_best(candidates: list[dict[str, Any]], *, query: str, title: str, objective: str = "") -> Optional[dict[str, Any]]:
    usable = [c for c in candidates if c.get("url")]
    if not usable:
        return None
    return max(usable, key=lambda c: score_candidate(c, query=query, title=title, objective=objective))


def _unsplash_candidates(data: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for photo in data.get("results", []):
        user = photo.get("user") or {}
        out.append({
            "url": (photo.get("urls") or {}).get("regular"),
            "provider": "unsplash",
            "providerId": photo.get("id"),
            "attribution": f"Photo by {user.get('name', 'Unknown')} on Unsplash ({(user.get('links') or {}).get('html', '')})",
            "altText": photo.get("alt_description") or photo.get("description") or "",
            "tags": [t.get("title", "") for t in photo.get("tags") or [] if isinstance(t, dict)],
            "width": photo.get("width"), "height": photo.get("height"),
        })
    return out


def _pexels_candidates(data: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for photo in data.get("photos", []):
        out.append({
            "url": (photo.get("src") or {}).get("large"),
            "provider": "pexels",
            "providerId": str(photo.get("id")) if photo.get("id") is not None else None,
            "attribution": f"Photo by {photo.get('photographer', 'Unknown')} on Pexels ({photo.get('photographer_url', '')})",
            "altText": photo.get("alt") or "",
            "tags": [],
            "width": photo.get("width"), "height": photo.get("height"),
        })
    return out


async def _search(client: httpx.AsyncClient, query: str) -> tuple[list[dict[str, Any]], Optional[str]]:
    """Return (candidates, failure_reason). Tries Unsplash then Pexels."""
    reasons: list[str] = []
    unsplash_key = os.getenv("UNSPLASH_API_KEY")
    pexels_key = os.getenv("PEXELS_API_KEY")
    if unsplash_key:
        try:
            resp = await client.get(
                "https://api.unsplash.com/search/photos",
                headers={"Authorization": f"Client-ID {unsplash_key}"},
                params={"query": query, "orientation": "landscape", "per_page": 10, "content_filter": "high"},
            )
            if resp.status_code == 429:
                reasons.append("unsplash_rate_limited")
            elif resp.status_code != 200:
                reasons.append(f"unsplash_http_{resp.status_code}")
            else:
                cands = _unsplash_candidates(resp.json())
                if cands:
                    return cands, None
                reasons.append("unsplash_no_results")
        except Exception as exc:  # noqa: BLE001 - recorded, then fallback
            reasons.append(f"unsplash_error:{type(exc).__name__}")
    else:
        reasons.append("unsplash_key_missing")
    if pexels_key:
        try:
            resp = await client.get(
                "https://api.pexels.com/v1/search",
                headers={"Authorization": pexels_key},
                params={"query": query, "orientation": "landscape", "per_page": 10, "size": "large"},
            )
            if resp.status_code == 429:
                reasons.append("pexels_rate_limited")
            elif resp.status_code != 200:
                reasons.append(f"pexels_http_{resp.status_code}")
            else:
                cands = _pexels_candidates(resp.json())
                if cands:
                    return cands, None
                reasons.append("pexels_no_results")
        except Exception as exc:  # noqa: BLE001
            reasons.append(f"pexels_error:{type(exc).__name__}")
    else:
        reasons.append("pexels_key_missing")
    return [], ";".join(reasons) or "no_candidates"


def slide_query(slide: Slide) -> str:
    if slide.visual and slide.visual.query:
        return slide.visual.query.strip()
    if slide.imageQuery:
        return slide.imageQuery.strip()
    if slide.visualMetadata:
        return str((slide.visualMetadata.visualConfig or {}).get("imageQuery") or "").strip()
    return ""


async def resolve_slide_visual(
    slide: Slide,
    *,
    subject: str = "",
    client: Optional[httpx.AsyncClient] = None,
    use_cache: bool = True,
) -> Slide:
    """Resolve (or record failure for) one slide's picture. Never raises."""
    if slide.visual and slide.visual.asset and slide.visual.asset.status == "ready" and slide.visual.asset.url:
        return slide
    if not can_render_image_slide(slide):
        return slide
    query = slide_query(slide)
    family = "photo"
    if slide.visualMetadata and slide.visualMetadata.visualType == "illustration":
        family = "illustration"
    visual = slide.visual or SlideVisual(family=family, sourceStrategy="stock", query=query, altText=query)
    visual.family = visual.family if visual.family != "none" else family
    visual.sourceStrategy = visual.sourceStrategy if visual.sourceStrategy != "none" else "stock"
    visual.query = visual.query or query
    slide.visual = visual

    if subject.lower() in {"physics", "mathematics", "math"} and any(m in query.lower() for m in WEAK_QUERY_MARKERS):
        visual.asset = VisualAsset(status="skipped", failureReason="weak_generic_query_for_quantitative_subject")
        logger.info("visual skipped slide=%r reason=%s", slide.title, visual.asset.failureReason)
        return slide

    cache_key = f"{subject.lower()}::{' '.join(sorted(_tokens(query)))}"
    if use_cache and cache_key in _cache:
        visual.asset = _cache[cache_key].model_copy(deep=True)
        return slide

    own_client = client is None
    client = client or httpx.AsyncClient(timeout=12.0)
    try:
        candidates, reason = await _search(client, query)
        best = pick_best(candidates, query=query, title=slide.title, objective=slide.objective or "")
        if best is None:
            simplified = simplify_query(query)
            if simplified and simplified.lower() != query.lower():
                candidates, reason2 = await _search(client, simplified)
                best = pick_best(candidates, query=simplified, title=slide.title, objective=slide.objective or "")
                reason = reason2 or reason
        if best is None:
            visual.asset = VisualAsset(status="failed", failureReason=reason or "no_candidates")
            logger.warning("visual failed slide=%r query=%r reason=%s", slide.title, query, visual.asset.failureReason)
            return slide
        visual.asset = VisualAsset(
            status="ready", url=best["url"], provider=best.get("provider"),
            providerId=best.get("providerId"), attribution=best.get("attribution"),
            width=best.get("width"), height=best.get("height"),
        )
        visual.altText = visual.altText or best.get("altText") or query
        slide.imageUrl = best["url"]  # legacy mirror
        if use_cache:
            _cache[cache_key] = visual.asset.model_copy(deep=True)
        return slide
    finally:
        if own_client:
            await client.aclose()


async def resolve_deck_visuals(slides: list[Slide], *, subject: str = "", concurrency: int = 4) -> dict[str, int]:
    """Resolve all picture slides with bounded concurrency. Returns status counts."""
    semaphore = asyncio.Semaphore(concurrency)

    async with httpx.AsyncClient(timeout=12.0) as client:
        async def run(slide: Slide):
            async with semaphore:
                await resolve_slide_visual(slide, subject=subject, client=client)
        await asyncio.gather(*(run(s) for s in slides))
    # Phase 5: AI illustration fallback for failed stock slides only,
    # disabled by default and capped per deck.
    from app.services.ai_illustration import IllustrationConfig, generate_illustration

    config = IllustrationConfig.from_env()
    if config.active:
        generated = 0
        for slide in slides:
            if generated >= config.max_per_deck:
                break
            asset = slide.visual.asset if slide.visual else None
            if slide.visual and slide.visual.family in {"photo", "illustration"} and asset and asset.status == "failed":
                new_asset = await generate_illustration(slide, config)
                generated += 1
                if new_asset.status == "ready":
                    slide.visual.asset = new_asset
                    slide.visual.family = "illustration"
        logger.info("ai illustration fallback attempted=%d cap=%d", generated, config.max_per_deck)
    counts: dict[str, int] = {}
    for slide in slides:
        status = slide.visual.asset.status if slide.visual and slide.visual.asset else "none"
        counts[status] = counts.get(status, 0) + 1
    logger.info("visual resolution complete subject=%r counts=%s", subject, counts)
    return counts
