"""Native PPTX rendering for Mermaid diagrams and LaTeX equations (Phase 2).

No headless browser / mermaid CLI dependency: simple flowcharts are parsed
into nodes+edges and drawn with native PPTX shapes; anything unparseable
downgrades to an ordered step list (never silently dropped). Equations are
converted from common LaTeX to readable Unicode and drawn as a prominent
equation block.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class DiagramModel:
    nodes: list[str] = field(default_factory=list)
    edges: list[tuple[int, int, str]] = field(default_factory=list)
    valid: bool = False
    reason: str = ""


_NODE_RE = re.compile(r'([A-Za-z0-9_]+)\s*(?:\[\s*"?([^\]"]+)"?\s*\]|\(\s*"?([^)"]+)"?\s*\)|\{\s*"?([^}"]+)"?\s*\})')
_EDGE_RE = re.compile(r'([A-Za-z0-9_]+)(?:\s*(?:\[[^\]]*\]|\([^)]*\)|\{[^}]*\}))?\s*-->(?:\|([^|]*)\|)?\s*([A-Za-z0-9_]+)')


def parse_mermaid(code: str) -> DiagramModel:
    if not code or not code.strip():
        return DiagramModel(valid=False, reason="empty_mermaid_code")
    labels: dict[str, str] = {}
    order: list[str] = []

    def ensure(node_id: str, label: str | None = None):
        if node_id not in labels:
            labels[node_id] = (label or node_id).strip()
            order.append(node_id)
        elif label:
            labels[node_id] = label.strip()

    for match in _NODE_RE.finditer(code):
        ensure(match.group(1), next((g for g in match.groups()[1:] if g), None))
    raw_edges: list[tuple[str, str, str]] = []
    for match in _EDGE_RE.finditer(code):
        src, edge_label, dst = match.group(1), (match.group(2) or "").strip(), match.group(3)
        ensure(src)
        ensure(dst)
        raw_edges.append((src, dst, edge_label))
    nodes = [labels[n] for n in order][:8]
    index = {n: i for i, n in enumerate(order[:8])}
    edges = [(index[s], index[d], lbl) for s, d, lbl in raw_edges if s in index and d in index]
    if len(nodes) < 2:
        return DiagramModel(nodes=nodes, edges=edges, valid=False, reason="too_few_nodes")
    return DiagramModel(nodes=nodes, edges=edges, valid=True)


_GREEK = {
    r"\alpha": "α", r"\beta": "β", r"\gamma": "γ", r"\delta": "δ", r"\theta": "θ",
    r"\lambda": "λ", r"\mu": "μ", r"\pi": "π", r"\sigma": "σ", r"\omega": "ω",
    r"\Delta": "Δ", r"\Sigma": "Σ", r"\Omega": "Ω",
}
_SYMBOLS = {
    r"\times": "×", r"\cdot": "·", r"\div": "÷", r"\pm": "±", r"\leq": "≤",
    r"\geq": "≥", r"\neq": "≠", r"\approx": "≈", r"\infty": "∞",
    r"\rightarrow": "→", r"\leftarrow": "←", r"\Rightarrow": "⇒",
}
_SUPER = str.maketrans("0123456789+-=()n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿ")
_SUB = str.maketrans("0123456789+-=()aeox", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₒₓ")


def latex_to_readable(tex: str) -> str:
    text = (tex or "").strip().strip("$").strip()
    # \frac{a}{b} -> (a)/(b), repeat for nesting
    for _ in range(5):
        new = re.sub(r"\\d?frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1)/(\2)", text)
        if new == text:
            break
        text = new
    text = re.sub(r"\\sqrt\{([^{}]+)\}", r"√(\1)", text)
    text = re.sub(r"\\sqrt\s*([A-Za-z0-9])", r"√\1", text)
    for src, dst in {**_GREEK, **_SYMBOLS}.items():
        text = text.replace(src, dst)
    text = re.sub(r"\^\{([^{}]+)\}", lambda m: m.group(1).translate(_SUPER), text)
    text = re.sub(r"\^([A-Za-z0-9])", lambda m: m.group(1).translate(_SUPER), text)
    text = re.sub(r"_\{([^{}]+)\}", lambda m: m.group(1).translate(_SUB), text)
    text = re.sub(r"_([A-Za-z0-9])", lambda m: m.group(1).translate(_SUB), text)
    text = re.sub(r"\\(?:left|right|big|Big|displaystyle)\b", "", text)
    text = re.sub(r"\\[a-zA-Z]+", "", text)  # drop remaining commands, keep argument text
    text = text.replace("{", "").replace("}", "")
    return re.sub(r"\s+", " ", text).strip()
