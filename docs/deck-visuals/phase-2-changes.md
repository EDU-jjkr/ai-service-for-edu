# Phase 2 — Diagram + equation rendering in PPTX (ai-service)

Stacked on Phase 1 PR #3. Merge in phase order.

## Why
The agent could emit mermaid diagrams and LaTeX equations, preview rendered
them, but PPTX silently dropped both. The only "curated" visual was a fake
Pillow placeholder card. Dead visual modules/config misled future work.

## What changed
- `app/services/diagram_renderer.py` (new) — dependency-free Mermaid
  flowchart parser (nodes/edges/labels, max 8 nodes) and LaTeX→readable
  Unicode converter (fractions, roots, Greek, super/subscripts, symbols).
- `app/services/pptx_renderer.py` — diagram slides drawn with native PPTX
  shapes + arrow glyphs + caption; unparseable Mermaid downgrades to an
  ordered process-steps list with a warning log (never silent). Equation
  slides get a prominent equation block. Routing applies in both structured
  and legacy content paths. Chart rendering unchanged.
- `app/services/stock_photo_service.py` — Pillow curated placeholder card
  removed; curated markers now log and fall back to designed text/diagram
  layout until real curated assets exist.
- `.env.example` — dead `ENABLE_DALLE` removed (AI illustrations are Phase 5,
  disabled by default).
- Deleted dead modules with no imports in the live flow:
  `app/services/visual_routing.py`, `app/services/visual_generator.py`,
  `app/services/placeholder_generator.py`.
- `tests/test_diagram_math_render.py` — parser, LaTeX conversion, and
  end-to-end PPTX text assertions for diagram + equation slides.

## How to test
```bash
python -m pytest tests/test_diagram_math_render.py tests/test_visual_resolver.py tests/test_stock_photo_contract.py -q
```

## Test results actually run
- Above command → **13 passed** (local venv, Python 3.12).

## Known limitations / follow-ups
- Mermaid support is flowchart-style node/edge diagrams (the agent's output
  shape); exotic Mermaid syntax downgrades to steps. No headless rendering.
- Equation rendering is readable Unicode text, not typeset maths; complex
  nested LaTeX will be approximate.
- Curated diagram asset library (real SVG/PNG) deferred; no fake assets claimed.
- Frontend already rendered mermaid/math, so no frontend PR in this phase.
