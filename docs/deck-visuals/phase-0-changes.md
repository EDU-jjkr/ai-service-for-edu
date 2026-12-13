# Phase 0 — Stock-photo contract fix (ai-service)

## Why
Stock-photo slides got `imageQuery` but no `visualMetadata`, while the PPTX
renderer and layout selector required `visualMetadata.visualType` before
fetching a picture. Pictures were therefore systematically skipped in PPTX
export and slides fell back to text-only layouts.

## What changed
- `app/routers/deck.py` — `_visual_metadata_from_spec` now returns
  `VisualMetadata(visualType="stock_photo", visualConfig={"imageQuery": …},
  generatedBy="unsplash", confidence=80)` for `stock_photo` specs with a
  non-empty query; empty query / `none` / unknown still return `None`.
- `app/services/layout_selector.py` — new single predicate
  `can_render_image_slide(slide)`: true for canonical stock/illustration/photo
  metadata (query from slide or metadata) and for legacy slides carrying only
  `imageQuery`; false when the primary visual is chart/diagram/math.
  `_can_render_image_layout` delegates to it.
- `app/services/pptx_renderer.py` — removed duplicated `has_real_visual`
  gates; content and structured-layout paths use `can_render_image_slide`.
  `_fetch_image` falls back to `visualMetadata.visualConfig.imageQuery`.
- `tests/test_stock_photo_contract.py` — regression tests (mocked stock fetch):
  canonical slide can render, legacy imageQuery-only slide can render, chart
  slide is not an image slide, stock slide lands a PICTURE shape in the PPTX,
  failed fetch falls back with no picture.

## How to test
```bash
python -m pytest tests/test_stock_photo_contract.py -q
```
Manual: generate a deck whose hook/concept slide chooses `stock_photo`,
export PPTX, confirm the photo is present (unzip PPTX → `ppt/media/`).

## Test results actually run
- `python -m pytest tests/test_stock_photo_contract.py -q` → **5 passed**
  (local venv, Python 3.12; python-pptx 1.0.2 used locally because the pinned
  0.6.21 does not import on Python 3.12 — requirements.txt unchanged).
- Full existing test suite not run in this phase (heavy optional deps);
  run in CI / service environment.

## Known limitations / follow-ups
- Still fetches stock at PPTX render time; Phase 1 resolves once server-side
  and stores provider URL + attribution so preview and PPTX match.
- Frontend preview still uses browser Unsplash in Phase 0 (interim env doc in
  the edu-frontend Phase 0 PR); removed in Phase 1.
- Diagram/math visuals still not rendered in PPTX — Phase 2.
