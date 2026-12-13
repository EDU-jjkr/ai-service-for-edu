# Phase 1 — Visual resolver + stored provider asset (ai-service)

Stacked on Phase 0 PR #2. Merge in phase order.

## Why
Preview fetched a random browser-side Unsplash photo; PPTX fetched separately
at render time; failures were silent. Pictures must resolve once, server-side,
with the same asset in preview and PPTX.

## What changed
- `app/models/lesson_schema.py` — canonical `SlideVisual` + `VisualAsset`
  (`status/url/provider/providerId/attribution/width/height/failureReason`);
  `Slide.visual` field. Legacy `imageQuery`/`visualMetadata`/`imageUrl` mirror it.
- `app/services/visual_resolver.py` (new) — async httpx stock search:
  Unsplash (10 candidates) → Pexels fallback, relevance scoring
  (alt/tag overlap + resolution/aspect), one simplified-query retry,
  in-process cache by normalized query+subject, quantitative-subject generic
  query guard, explicit `failed`/`skipped` status with reason, structured logs,
  bounded-concurrency deck resolution. Stores provider URL only — **no new
  storage infra / no Supabase**.
- `app/routers/deck.py` — planned-deck generation resolves visuals after
  metadata merge; `/render-pptx` backfills missing assets for legacy decks.
  Resolution failure never blocks deck generation.
- `app/services/pptx_renderer.py` — embeds the stored asset URL (downloaded
  server-side) first; legacy stock fetch only as fallback.
- `app/services/layout_selector.py` — ready stored asset counts as renderable.
- `tests/test_visual_resolver.py` — scoring picks relevant candidate over
  first result; resolve stores URL/attribution; 429 records failure reason;
  query simplification. Mocked transport, no live provider calls.

## How to test
```bash
python -m pytest tests/test_visual_resolver.py tests/test_stock_photo_contract.py -q
```
Manual: generate deck → slide.visual.asset.status=ready with URL; preview and
PPTX show same image; reload does not change it.

## Test results actually run
- Above command → **9 passed** (local venv, Python 3.12, python-pptx 1.0.2
  locally; requirements unchanged).

## Known limitations / follow-ups
- Provider URL stored, not copied to own storage (deferred by decision).
- Cache is in-process only; shared cache is a later optimisation.
- Diagram/math PPTX rendering is Phase 2; layout/text system Phase 3;
  teacher replace UI Phase 4; AI illustrations Phase 5.
