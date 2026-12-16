"""Gamma AI presentation generation integration (Advanced Engine).

Uses Gamma Public REST API (https://developers.gamma.app/) with the same core
lesson prompt stack and enforces a strict ceiling of 10 slides per generation.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Any, Optional

import httpx
from pptx import Presentation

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
from app.services.pedagogy_flows import select_pedagogy_flow
from app.services.prompt_stack import build_gamma_deck_input_prompt

logger = logging.getLogger(__name__)

GAMMA_MAX_SLIDES = 10
DEFAULT_GAMMA_BASE_URL = "https://public-api.gamma.app/v1.0"
DEFAULT_POLL_INTERVAL_SECONDS = 5.0
DEFAULT_TIMEOUT_SECONDS = 180.0
GAMMA_ASSETS_DIR = Path(__file__).resolve().parents[2] / "static" / "gamma_slides"
_SAFE_GAMMA_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,80}$")
_SLIDE_INDEX_RE = re.compile(r"^(\d+)")

_GAMMA_THEME_MAP: dict[str, str] = {
    "default": "default-light",
    "dark": "default-dark",
    "blueprint": "icebreaker",
    "mathematics": "default-light",
    "science_nature": "breeze",
}


def resolve_gamma_slide_count(requested_slides: Optional[int]) -> int:
    """Enforce Gamma's strict per-generation cap of 10 slides."""
    max_configured = int(os.getenv("GAMMA_MAX_SLIDES", str(GAMMA_MAX_SLIDES)) or GAMMA_MAX_SLIDES)
    ceiling = min(max_configured, GAMMA_MAX_SLIDES) if max_configured > 0 else GAMMA_MAX_SLIDES
    if requested_slides is None:
        return ceiling
    try:
        parsed = int(requested_slides)
    except (TypeError, ValueError):
        return ceiling
    if parsed <= 0:
        return ceiling
    return min(parsed, ceiling)


def derive_gamma_embed_url(gamma_url: Optional[str], gamma_id: Optional[str]) -> Optional[str]:
    """Derive a Gamma iframe-embeddable URL from gammaUrl or gammaId."""
    if isinstance(gamma_url, str) and gamma_url.strip():
        clean = gamma_url.strip().rstrip("/")
        if "/embed/" in clean:
            return clean
        if "/docs/" in clean:
            return clean.replace("/docs/", "/embed/", 1)
        slug = clean.rsplit("/", 1)[-1]
        if slug:
            return f"https://gamma.app/embed/{slug}"
    if isinstance(gamma_id, str) and gamma_id.strip():
        return f"https://gamma.app/embed/{gamma_id.strip()}"
    return None


def _infer_slide_metadata(index: int, total: int, title: str, content: str) -> tuple[SlideType, BloomLevel]:
    combined = f"{title} {content}".lower()
    if index == 0:
        return SlideType.INTRODUCTION, BloomLevel.REMEMBER
    if index == total - 1 or any(kw in combined for kw in ("summary", "recap", "takeaway", "review")):
        return SlideType.SUMMARY, BloomLevel.CREATE
    if any(kw in combined for kw in ("quiz", "assessment", "challenge", "evaluate", "test")):
        return SlideType.ASSESSMENT, BloomLevel.ANALYZE
    if any(kw in combined for kw in ("practice", "activity", "exercise", "problem", "example", "try")):
        return SlideType.ACTIVITY, BloomLevel.APPLY
    return SlideType.CONCEPT, BloomLevel.UNDERSTAND


def extract_slides_from_pptx_bytes(
    pptx_bytes: bytes,
    max_slides: int = GAMMA_MAX_SLIDES,
) -> list[Slide]:
    """Parse real slide titles, bullet text, and speaker notes from a Gamma PPTX export."""
    presentation = Presentation(BytesIO(pptx_bytes))
    extracted: list[Slide] = []
    raw_slides = list(presentation.slides)[:max_slides]
    total = len(raw_slides)

    for idx, pptx_slide in enumerate(raw_slides):
        title_text = ""
        if pptx_slide.shapes.title and pptx_slide.shapes.title.has_text_frame:
            title_text = pptx_slide.shapes.title.text_frame.text.strip()

        body_lines: list[str] = []
        seen_lines: set[str] = set()
        if title_text:
            seen_lines.add(title_text.lower())

        for shape in pptx_slide.shapes:
            if not shape.has_text_frame:
                continue
            for paragraph in shape.text_frame.paragraphs:
                line = paragraph.text.strip()
                if not line:
                    continue
                if not title_text and len(line) <= 120:
                    title_text = line
                    seen_lines.add(line.lower())
                    continue
                normalized_key = line.lower()
                if normalized_key in seen_lines:
                    continue
                seen_lines.add(normalized_key)
                body_lines.append(line)

        notes_text = ""
        try:
            if pptx_slide.has_notes_slide and pptx_slide.notes_slide.notes_text_frame:
                notes_text = pptx_slide.notes_slide.notes_text_frame.text.strip()
        except Exception:
            notes_text = ""

        slide_title = title_text or f"Slide {idx + 1}"
        if body_lines:
            content_text = "\n".join(
                line if line.startswith(("•", "-", "*")) else f"• {line}"
                for line in body_lines
            )
        else:
            content_text = slide_title

        slide_type, bloom_level = _infer_slide_metadata(idx, total, slide_title, content_text)
        extracted.append(
            Slide(
                title=slide_title,
                content=content_text,
                order=idx + 1,
                slideType=slide_type,
                bloom_level=bloom_level,
                objective=f"Understand {slide_title}",
                speakerNotes=notes_text or None,
            )
        )

    if not extracted:
        raise RuntimeError("Gamma PPTX export contained zero slides")

    return extracted


async def _poll_gamma_generation(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    generation_id: str,
    timeout_seconds: float,
    poll_interval: float = DEFAULT_POLL_INTERVAL_SECONDS,
) -> dict[str, Any]:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_seconds

    while True:
        status_resp = await client.get(
            f"{base_url}/generations/{generation_id}",
            headers=headers,
        )
        if status_resp.status_code >= 400:
            raise RuntimeError(
                f"Gamma status check failed ({status_resp.status_code}): {status_resp.text[:300]}"
            )

        payload = status_resp.json()
        status = str(payload.get("status") or "").lower()

        if status == "completed":
            return payload

        if status == "failed":
            error_info = payload.get("error") or {}
            msg = (
                error_info.get("message")
                if isinstance(error_info, dict)
                else str(error_info)
            )
            raise RuntimeError(f"Gamma generation failed: {msg or 'Unknown Gamma error'}")

        if loop.time() >= deadline:
            raise RuntimeError(
                f"Gamma generation timed out after {int(timeout_seconds)} seconds"
            )

        await asyncio.sleep(poll_interval)


def sanitize_gamma_id(gamma_id: str) -> str:
    cleaned = (gamma_id or "").strip()
    if not _SAFE_GAMMA_ID_RE.match(cleaned):
        raise ValueError(f"Invalid Gamma ID: {gamma_id!r}")
    return cleaned


def _asset_url(gamma_id: str, filename: str) -> str:
    return f"/ai/gamma-assets/{gamma_id}/{filename}"


def list_cached_gamma_pngs(gamma_id: str) -> list[str]:
    safe_id = sanitize_gamma_id(gamma_id)
    folder = GAMMA_ASSETS_DIR / safe_id
    if not folder.is_dir():
        return []
    files = sorted(
        (p.name for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".png"),
        key=lambda name: (int(m.group(1)) if (m := re.search(r"(\d+)", name)) else 9999, name),
    )
    return [_asset_url(safe_id, name) for name in files[:GAMMA_MAX_SLIDES]]


def save_gamma_png_archive(
    gamma_id: str,
    raw_bytes: bytes,
    max_slides: int = GAMMA_MAX_SLIDES,
) -> list[str]:
    """Extract and cache ordered PNG slide images (max 10) from Gamma PNG export output."""
    safe_id = sanitize_gamma_id(gamma_id)
    target_dir = GAMMA_ASSETS_DIR / safe_id
    target_dir.mkdir(parents=True, exist_ok=True)

    for existing in target_dir.glob("*.png"):
        existing.unlink(missing_ok=True)

    saved_urls: list[str] = []
    if zipfile.is_zipfile(BytesIO(raw_bytes)):
        with zipfile.ZipFile(BytesIO(raw_bytes)) as zf:
            png_entries = [
                info
                for info in zf.infolist()
                if not info.is_dir() and info.filename.lower().endswith(".png")
            ]

            def _entry_sort_key(info: zipfile.ZipInfo) -> tuple[int, str]:
                basename = Path(info.filename).name
                match = _SLIDE_INDEX_RE.match(basename)
                return (int(match.group(1)) if match else 9999, basename.lower())

            png_entries.sort(key=_entry_sort_key)
            for idx, entry in enumerate(png_entries[:max_slides], start=1):
                filename = f"slide_{idx:02d}.png"
                (target_dir / filename).write_bytes(zf.read(entry))
                saved_urls.append(_asset_url(safe_id, filename))
    elif raw_bytes.startswith(b"\x89PNG"):
        filename = "slide_01.png"
        (target_dir / filename).write_bytes(raw_bytes)
        saved_urls.append(_asset_url(safe_id, filename))

    return saved_urls


async def _ensure_export_url(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    gamma_id: str,
    export_as: str,
    initial_url: Optional[str] = None,
) -> Optional[str]:
    if isinstance(initial_url, str) and initial_url.strip():
        return initial_url.strip()

    export_resp = await client.post(
        f"{base_url}/gammas/{gamma_id}/export",
        headers=headers,
        json={"exportAs": export_as},
    )
    if export_resp.status_code >= 400:
        return None

    export_data = export_resp.json()
    if isinstance(export_data.get("exportUrl"), str) and export_data["exportUrl"].strip():
        return export_data["exportUrl"].strip()

    export_id = export_data.get("exportId") or export_data.get("id")
    if not export_id:
        return None

    for _ in range(20):
        poll_export = await client.get(f"{base_url}/exports/{export_id}", headers=headers)
        if poll_export.status_code < 400:
            poll_data = poll_export.json()
            if isinstance(poll_data.get("exportUrl"), str) and poll_data["exportUrl"].strip():
                return poll_data["exportUrl"].strip()
            if str(poll_data.get("status") or "").lower() == "failed":
                break
        await asyncio.sleep(2.5)

    return None


async def _ensure_pptx_export_url(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    completed_payload: dict[str, Any],
) -> Optional[str]:
    export_url = completed_payload.get("exportUrl")
    if isinstance(export_url, str) and export_url.strip():
        return export_url.strip()

    gamma_id = completed_payload.get("gammaId")
    if not gamma_id:
        return None

    return await _ensure_export_url(
        client=client,
        base_url=base_url,
        headers=headers,
        gamma_id=str(gamma_id),
        export_as="pptx",
    )


async def export_and_cache_gamma_pngs(
    gamma_id: str,
    client: Optional[httpx.AsyncClient] = None,
    base_url: Optional[str] = None,
    headers: Optional[dict[str, str]] = None,
) -> list[str]:
    """Render and cache Gamma slides as PNGs (one image per actual Gamma slide, max 10)."""
    safe_id = sanitize_gamma_id(gamma_id)
    cached = list_cached_gamma_pngs(safe_id)
    if cached:
        return cached

    api_key = (os.getenv("GAMMA_API_KEY") or "").strip()
    if not api_key and not headers:
        return []

    resolved_base = (base_url or os.getenv("GAMMA_API_BASE_URL") or DEFAULT_GAMMA_BASE_URL).strip().rstrip("/")
    resolved_headers = headers or {
        "Content-Type": "application/json",
        "X-API-KEY": api_key,
    }

    async def _run(active_client: httpx.AsyncClient) -> list[str]:
        png_export_url = await _ensure_export_url(
            client=active_client,
            base_url=resolved_base,
            headers=resolved_headers,
            gamma_id=safe_id,
            export_as="png",
        )
        if not png_export_url:
            return []
        archive_resp = await active_client.get(png_export_url, follow_redirects=True)
        if archive_resp.status_code >= 400:
            return []
        return save_gamma_png_archive(safe_id, archive_resp.content, max_slides=GAMMA_MAX_SLIDES)

    if client is not None:
        return await _run(client)

    async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=15.0)) as new_client:
        return await _run(new_client)


async def generate_gamma_deck(request: DeckGenerateRequest) -> LessonDeck:
    """Generate a deck via Gamma AI using the core prompt stack (capped at 10 slides)."""
    api_key = (os.getenv("GAMMA_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError(
            "Gamma AI engine is not configured (GAMMA_API_KEY is missing)."
        )

    base_url = (os.getenv("GAMMA_API_BASE_URL") or DEFAULT_GAMMA_BASE_URL).strip().rstrip("/")
    timeout_seconds = float(os.getenv("GAMMA_TIMEOUT_SECONDS", str(DEFAULT_TIMEOUT_SECONDS)))

    topics_list = request.topics if request.topics else ([request.topic] if request.topic else [])
    topic = request.topic or ", ".join(str(t) for t in topics_list if t)
    num_cards = resolve_gamma_slide_count(request.numSlides)

    pedagogy_flow = select_pedagogy_flow(
        subject=request.subject,
        additional_instructions=request.additionalInstructions,
        requested_flow=request.pedagogyFlow,
    ).flow_id

    input_text, additional_instructions = build_gamma_deck_input_prompt(
        topic=topic,
        subject=request.subject,
        grade_level=request.gradeLevel,
        chapter=request.chapter,
        pedagogy_flow=pedagogy_flow,
        additional_instructions=request.additionalInstructions,
        num_slides=num_cards,
    )

    headers = {
        "Content-Type": "application/json",
        "X-API-KEY": api_key,
    }

    payload: dict[str, Any] = {
        "inputText": input_text,
        "textMode": "generate",
        "format": "presentation",
        "numCards": num_cards,
        "exportAs": "pptx",
        "sharingOptions": {
            "externalAccess": "view",
        },
        "textOptions": {
            "tone": "educational, clear, engaging",
            "audience": f"Grade {request.gradeLevel} {request.subject} students in classroom",
        },
    }
    if additional_instructions:
        payload["additionalInstructions"] = additional_instructions

    mapped_theme = _GAMMA_THEME_MAP.get((request.theme or "").strip().lower())
    if mapped_theme:
        payload["themeId"] = mapped_theme

    logger.info(
        "[GAMMA ENGINE] Starting generation for topic='%s', numCards=%d",
        topic,
        num_cards,
    )

    async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=15.0)) as client:
        create_resp = await client.post(
            f"{base_url}/generations",
            headers=headers,
            json=payload,
        )
        if create_resp.status_code >= 400:
            raise RuntimeError(
                f"Gamma API request failed ({create_resp.status_code}): {create_resp.text[:400]}"
            )

        create_data = create_resp.json()
        generation_id = create_data.get("generationId") or create_data.get("id")
        if not generation_id:
            raise RuntimeError("Gamma API did not return a generationId")

        completed_data = await _poll_gamma_generation(
            client=client,
            base_url=base_url,
            headers=headers,
            generation_id=generation_id,
            timeout_seconds=timeout_seconds,
        )

        gamma_id = completed_data.get("gammaId")
        gamma_url = completed_data.get("gammaUrl")
        export_url = await _ensure_pptx_export_url(
            client=client,
            base_url=base_url,
            headers=headers,
            completed_payload=completed_data,
        )

        slides: list[Slide] = []
        if export_url:
            pptx_resp = await client.get(export_url, follow_redirects=True)
            if pptx_resp.status_code >= 400:
                raise RuntimeError(
                    f"Failed to download Gamma PPTX export ({pptx_resp.status_code})"
                )
            slides = extract_slides_from_pptx_bytes(
                pptx_resp.content,
                max_slides=GAMMA_MAX_SLIDES,
            )
        else:
            raise RuntimeError(
                "Gamma generation completed without a downloadable PPTX exportUrl"
            )

        gamma_slide_images: list[str] = []
        if gamma_id:
            try:
                gamma_slide_images = await export_and_cache_gamma_pngs(
                    gamma_id=str(gamma_id),
                    client=client,
                    base_url=base_url,
                    headers=headers,
                )
            except Exception as png_err:
                logger.warning("[GAMMA ENGINE] Failed to export PNG slide renders: %s", png_err)

        for idx, slide in enumerate(slides):
            if idx < len(gamma_slide_images):
                slide.gammaImageUrl = gamma_slide_images[idx]

    embed_url = derive_gamma_embed_url(gamma_url, gamma_id)
    learning_objectives = [
        LearningObjective(
            objective=slide.objective or slide.title,
            bloom_level=slide.bloom_level,
        )
        for slide in slides[:3]
    ]

    return LessonDeck(
        meta=LessonMetadata(
            topic=topic,
            grade=request.gradeLevel,
            subject=request.subject,
            standards=[],
            theme=request.theme or "default",
            pedagogical_model="I_DO_WE_DO_YOU_DO",
            pedagogical_flow=pedagogy_flow,
            engine="gamma",
            gammaId=gamma_id,
            gammaUrl=gamma_url,
            gammaEmbedUrl=embed_url,
            exportUrl=export_url,
            gammaSlideImages=gamma_slide_images,
            visualPlan={
                "visualSlides": len(slides),
                "totalSlides": len(slides),
                "engine": "gamma",
                "maxSlidesCap": GAMMA_MAX_SLIDES,
            },
        ),
        structure=LearningStructure(
            learning_objectives=learning_objectives,
            vocabulary=[],
            prerequisites=[],
            bloom_progression=[slide.bloom_level for slide in slides],
        ),
        slides=slides,
    )
