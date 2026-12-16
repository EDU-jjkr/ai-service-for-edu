# Phase 4 — Visual repair loop (ai-service)

Stacked on Phase 3 PR #5. Merge in phase order.

## What changed
- `app/services/visual_repair.py` (new) — `apply_visual_action`:
  replace (editable query), regenerate (same spec, cache bypass),
  remove (skipped/teacher_removed_visual), switch (photo/none).
  All resolve through the Phase 1 resolver.
- `app/services/visual_resolver.py` — `force` param bypasses cache.
- `app/routers/deck.py` — stateless `POST /slides/visual-repair`
  (EDU backend persists returned slide); legacy `update-visual` now
  regenerates through the resolver instead of only changing the query.
- `tests/test_visual_repair.py` — remove/replace/validation tests (mocked resolver).

## How to test
```bash
python -m pytest tests/ -q
```

## Test results actually run
- Above → **20 passed** (local venv).

## Limitations
- Switch supports photo/none; switching to diagram/chart needs spec
  generation and is deferred. PPTX reflects repair because export embeds
  the stored asset (Phase 1).
