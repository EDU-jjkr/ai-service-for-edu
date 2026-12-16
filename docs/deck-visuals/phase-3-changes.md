# Phase 3 — Layout system v2 (ai-service)

Stacked on Phase 2 PR #4. Merge in phase order.

## Why
Slides were dense (prompts asked for 6–8 thorough bullets), one layout
repeated, and visual policy pushed explain slides to `labeled_explainer`,
which has no renderer. Gamma-style fix: constrained layout slots, text
budgets, deck-level art direction.

## What changed
- `app/services/layout_registry.py` — `CORE_LAYOUTS_V2`: hero, concept-image,
  concept-focus, diagram-focus, process, comparison, chart-insight,
  worked-example, guided/independent-practice, summary-grid, section; each
  with slots + max bullets + max chars/bullet. `enforce_text_budget()` moves
  overflow detail to speaker notes (never deletes, never unreadable shrink).
  `choose_layout()` avoids immediate layout repetition.
- `app/services/visual_policy.py` — policy is routing guidance to families
  with real renderers (process_diagram/editorial_image/comparison/equation/
  chart); `labeled_explainer` removed.
- `app/agents/deck_agents.py` — prompts now ask 3–5 brief bullets
  (<110 chars), detail in speakerNotes.
- `app/models/lesson_schema.py` — `LessonMetadata.imageStyle` (deck art
  direction) + `visualPlan` summary.
- `app/routers/deck.py` — planned generation enforces budgets, sets default
  imageStyle by subject, records visualPlan counts after resolution.
- `tests/test_layout_system.py` — registry/budget/variety/policy tests.

## How to test
```bash
python -m pytest tests/ -q
```

## Test results actually run
- Above → **17 passed** (local venv).

## Known limitations / follow-ups
- PPTX renderer still maps v2 ids onto existing slide builders; per-layout
  pixel redesign deferred.
- Frontend parity is registry/budget level (companion PR), not full
  component-per-layout redesign.
- imageStyle is recorded and used by Phase 5 prompt template; stock search
  does not yet append it to queries (would hurt relevance).
