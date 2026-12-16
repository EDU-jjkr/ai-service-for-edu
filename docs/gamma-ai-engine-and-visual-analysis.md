# Gamma AI Advanced Engine & Core Slide Visual Analysis (`ai-service`)

Stacked on `deck-visuals/phase-5-ai-illustrations` (PR #7).

## Overview
Teachers can choose between **Core Engine** (`engine="core"`) and **Advanced Engine** (`engine="gamma"` / `"advanced"`). When Advanced Engine is selected, `ai-service` builds the exact same core lesson prompt stack (`build_lesson_planner_prompt` + audience separation + Bloom's progression) via `build_gamma_deck_input_prompt`, submits it to Gamma's Public REST API (`https://public-api.gamma.app/v1.0`), enforces a strict **10-slide maximum per generation**, and extracts both:
1. Structured slide text, metadata, and speaker notes from Gamma's `.pptx` export (`python-pptx`), and
2. High-resolution per-slide `.png` renders exported from Gamma so the frontend renders Gamma's actual slides directly instead of falling back to Core React templates.

---

## Architecture & Key Changes

### 1. Configuration & Schemas
- **`.env.example`** — documents `GAMMA_API_KEY`, `GAMMA_API_BASE_URL=https://public-api.gamma.app/v1.0`, `GAMMA_MAX_SLIDES=10`, and `GAMMA_TIMEOUT_SECONDS=180`. (Live keys stay strictly in gitignored `.env`.)
- **`.gitignore`** — ignores `static/gamma_slides/` so cached PNG renders are never committed.
- **`app/models/lesson_schema.py`**:
  - Added `engine`, `gammaId`, `gammaUrl`, `gammaEmbedUrl`, `exportUrl`, and `gammaSlideImages` to `LessonMetadata`.
  - Added `gammaImageUrl` to `Slide`.
  - Added `engine: Optional[str] = "core"` to `DeckGenerateRequest`.

### 2. Prompt Parity (`app/services/prompt_stack.py`)
- **`build_gamma_deck_input_prompt(...)`** wraps `build_lesson_planner_prompt` verbatim (`system_prompt` + `user_prompt`), adds classroom audience separation instructions (student-readable slide text vs teacher speaker notes), forwards `additional_instructions`, and enforces `slide_budget = min(max(int(num_slides or 10), 1), 10)`.
- Removed duplicate definitions of `build_gamma_deck_input_prompt` that existed in earlier drafts.

### 3. Gamma Client & Asset Cache (`app/services/gamma_service.py`)
- **Slide cap enforcement:** `GAMMA_MAX_SLIDES = 10` and `resolve_gamma_slide_count(...)` clamp any requested count (including `None`, `<= 0`, `16`, or `25`) to at most `10` cards (`numCards`) and slice parsed PPTX/PNG outputs to `<= 10`.
- **Shareability:** Sends `"sharingOptions": {"externalAccess": "view"}` on `POST /v1.0/generations` so `gammaUrl` links open cleanly externally.
- **Why PNG slide rendering replaced `<iframe>` embeds:**
  - Probing `https://gamma.app/embed/{slug}` returned `X-Frame-Options: SAMEORIGIN` and Cloudflare protection (`403` / `Cf-Mitigated: challenge`), preventing inline `<iframe>` display.
  - Meanwhile, `POST /v1.0/gammas/{gammaId}/export` with `{"exportAs": "png"}` returns a `.zip` containing one high-res `.png` per card.
- **Natural integer slide sorting:** Gamma names zip entries `<n>_<Title>.png` (`1_...` through `10_...`). `save_gamma_png_archive(...)` sorts by integer prefix rather than lexicographical string order so `10_...png` never precedes `2_...png`, saving `slide_01.png` ... `slide_10.png` under `static/gamma_slides/{gamma_id}/`.
- **PPTX + PNG dual extraction:** `generate_gamma_deck(...)` extracts real slides/notes via `extract_slides_from_pptx_bytes(...)`, triggers `export_and_cache_gamma_pngs(...)`, and populates `slide.gammaImageUrl` and `meta.gammaSlideImages`.

### 4. Router Endpoints (`app/routers/deck.py`)
- Added `_resolve_deck_engine(engine)` treating `"gamma"` and `"advanced"` as `"gamma"`, and everything else as `"core"`.
- Wired Gamma routing in `/api/deck/generate-deck`, `/api/deck/generate-deck-pptx`, and `/api/deck/generate-complete`.
- Added `GET /api/deck/gamma-assets/{gamma_id}/{filename}` with path-traversal protection and automatic lazy PNG backfill (`export_and_cache_gamma_pngs`) for existing Gamma decks that lack local cached files.

---

## Core Engine vs. Gamma Visual Design Analysis

Comparing Gamma's exported slide PNGs (from the live `"The pH Scale"` deck `g_p3qnhzssc7y7e3w`) against Core Engine's current `SlideCard` ([frontend `DeckCarouselViewer.tsx`](../../frontend/src/components/teacher/DeckCarouselViewer.tsx)) and [app/services/pptx_renderer.py](../app/services/pptx_renderer.py) revealed four structural gaps:

| Dimension | Gamma AI Output (Observed) | Core Engine Current State |
| :--- | :--- | :--- |
| **Layout Diversity** | Asymmetric full-bleed cover heroes (`slide_01`), lead + 2+1 icon micro-cards + right bleed image (`slide_02`), top full-width diagram + asymmetric bottom callout pair (`slide_04`), numbered steps + structured reference table (`slide_06`). | Almost every Intro, Concept, and Summary slide uses the same 2-column box (`text left / bordered panel right`); `CORE_LAYOUTS_V2` (`layout_registry.py`) is not wired to distinct React card compositions in `SlideCard`. |
| **Canvas Chrome & Fallbacks** | Clean slide canvas without system tags or empty placeholders. | Projects `slideType` and `bloom_level` pills inside the slide; when visual assets are missing, renders static filler panels (`Visual Direction`, `Lesson Launch Anchor`, `Classroom Discussion Anchor`). |
| **Content Density & Micro-Structures** | 1–2 sentence narrative hooks, `6–12` word icon micro-cards, tables (`Quick Reference`), numbered badges (`1`, `2`, `3`), bold inline emphasis. | Primarily renders `• Label: sentence` lists; lacks native `table` and `calloutCard` blocks in the content pipeline. |
| **Diagrams & Art Direction** | Concept-specific illustrations and labeled diagrams (e.g., 0–14 pH infographic, full-bleed chemistry photography). | `diagram_renderer.py` approximates Mermaid graphs with basic PPTX shapes; Phase 5 AI illustrations remain disabled by default. |

### Recommended 4-Phase Core Upgrade Roadmap
1. **Phase 1 — Archetype-Driven Layouts & Zero Filler Chrome:** Remove `Visual Direction` / `Lesson Launch Anchor` / `Classroom Discussion Anchor` fallback cards; move `slideType` and Bloom pills to viewer chrome; wire `layoutCandidates` (`hero`, `bento`, `diagram-showcase`, `steps-table`, `comparison`, `summary-grid`) directly in `SlideCard` and `pptx_renderer.py`.
2. **Phase 2 — Micro-Card & Table Schema Support:** Extend `Slide` / `ContentBlock` with structured `table` (`headers`, `rows`) and highlighted `cards` payloads; enforce concise phrasing with inline bold highlights.
3. **Phase 3 — Selective AI Illustrations & Vector/PNG Diagrams:** Enable Phase 5 AI editorial illustrations selectively for 2–3 anchor slides per deck (`hero`, `hook`), and render Mermaid/LaTeX diagrams to crisp 2x PNG/SVG assets for PPTX parity.
4. **Phase 4 — Preview/Export Visual Parity:** Share exact layout coordinates/tokens between `DeckCarouselViewer.tsx` and `pptx_renderer.py` (or export high-DPI renders alongside native PPTX shapes).

---

## Verification

```bash
.\venv\Scripts\python.exe -m pytest tests/test_gamma_service.py tests/test_deck_response_contract.py -v
```
- **Result:** **16 passed** (`test_gamma_service.py` + `test_deck_response_contract.py`).
- Live endpoint smoke test confirmed `GET http://localhost:8000/api/deck/gamma-assets/g_p3qnhzssc7y7e3w/slide_01.png` returned `200 image/png` (`901189` bytes).
- Note: an earlier full `pytest` run hit 8 pre-existing failures outside Gamma (`test_curated_assets.py`, `test_layout_selector.py`, `test_lesson_narrative_planner.py`, `test_prompt_stack.py`, `test_visual_quality.py`).
