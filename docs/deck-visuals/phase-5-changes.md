# Phase 5 — AI illustrations, disabled by default (ai-service)

Stacked on Phase 4 PR #6. Merge in phase order.

## What changed
- `app/services/ai_illustration.py` (new) — provider behind the resolver:
  - **Disabled by default**: requires `ENABLE_AI_ILLUSTRATIONS=true` AND
    `AI_ILLUSTRATION_API_KEY`; per-deck cap `AI_ILLUSTRATION_MAX_PER_DECK`
    (default 3); model via `AI_ILLUSTRATION_MODEL`.
  - Prompt template: deck `imageStyle` + scene + educational/age-appropriate
    + **no text/no labels/no watermark**.
  - Status/cost-control logging (slide, model, attempts vs cap); failures
    return explicit failed asset, caller keeps stock/text fallback.
- `app/services/visual_resolver.py` — after stock resolution, only slides
  whose stock asset **failed** are eligible, up to the cap. Never the
  default picture path.
- `.env.example` — documented config, flag off.
- `app/routers/deck.py` — carryover fix: Phase 3 text-budget enforcement +
  `imageStyle`/`visualPlan` recording now actually wired into planned
  generation (the Phase 3 edit targeted a non-existent call pattern).
- `tests/test_ai_illustration.py` — disabled-by-default, prompt rules,
  mock-provider success/failure. **No paid generation calls in tests.**

## How to test
```bash
python -m pytest tests/ -q
```

## Test results actually run
- Above → **23 passed** (local venv).

## Known limitations / deferred decisions
- Generated asset is a provider URL; durable own-storage for generated
  files is still deferred (provider URLs can expire). Decide storage
  before enabling in production.
- No per-user/per-school budget or approval workflow yet; cap is per deck.
- Teacher explicit "generate illustration" action not added; fallback-only.
- Frontend/backend unchanged: illustration assets render via existing
  stored-asset path (Phase 1).
