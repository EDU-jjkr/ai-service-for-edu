import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pptx import Presentation

from app.models.lesson_schema import (
    LearningStructure, LessonDeck, LessonMetadata, Slide, VisualMetadata,
)
from app.services.diagram_renderer import latex_to_readable, parse_mermaid
from app.services.pptx_renderer import PPTXRenderer

MERMAID = """flowchart TD
    A["Sunlight"] --> B["Chlorophyll"]
    B --> C["Glucose + Oxygen"]
"""


def _deck(slides):
    return LessonDeck(
        meta=LessonMetadata(topic="Photosynthesis", subject="Biology", grade="7"),
        structure=LearningStructure(learning_objectives=[], vocabulary=[]),
        slides=slides,
    )


def _all_text(pptx_bytes):
    prs = Presentation(pptx_bytes)
    return "\n".join(
        shape.text for slide in prs.slides for shape in slide.shapes if hasattr(shape, "text")
    )


def test_parse_mermaid_nodes_and_edges():
    model = parse_mermaid(MERMAID)
    assert model.valid
    assert model.nodes == ["Sunlight", "Chlorophyll", "Glucose + Oxygen"]
    assert model.edges == [(0, 1, ""), (1, 2, "")]


def test_parse_mermaid_invalid_downgrades():
    model = parse_mermaid("not a diagram at all")
    assert not model.valid


def test_latex_to_readable():
    assert latex_to_readable(r"E = mc^2") == "E = mc²"
    assert latex_to_readable(r"\frac{a}{b} + \sqrt{x} \leq \pi") == "(a)/(b) + √(x) ≤ π"
    assert latex_to_readable(r"v_0 + at") == "v₀ + at"


def test_diagram_and_equation_land_in_pptx():
    slides = [
        Slide(title="Process", content="• Light drives the process", order=1,
              visualMetadata=VisualMetadata(visualType="diagram",
                  visualConfig={"generatedData": {"code": MERMAID, "diagramType": "flowchart"}})),
        Slide(title="Equation", content="• Energy relation", order=2,
              visualMetadata=VisualMetadata(visualType="math",
                  visualConfig={"generatedData": {"equations": [r"E = mc^2"], "displayMode": "block"}})),
    ]
    out = asyncio.run(PPTXRenderer().render_lesson_deck(_deck(slides)))
    text = _all_text(out)
    assert "Sunlight" in text and "Chlorophyll" in text and "Glucose + Oxygen" in text
    assert "E = mc²" in text
