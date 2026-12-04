"""model.json -> other diagram formats. Mermaid first: it renders in GitHub, GitLab and most wikis.

Solid arrows are facts (config, code, observed); dashed arrows are claims (attested, declared), as in the map.
"""
from __future__ import annotations

import re

from .model import FACTS, is_within

MAX_EDGES = 400


def _node(element_id: str) -> str:
    return "n_" + re.sub(r"[^A-Za-z0-9_]", "_", element_id)


def _label(text) -> str:
    """Mermaid label text: quotes and brackets cannot close the label, and no HTML reaches the renderer."""
    clean = re.sub(r"[\x00-\x1f\x7f]", " ", str(text))[:80]
    return "".join(f"#{ord(c)};" if c in '"<>[]{}()|#&;`\\' else c for c in clean)


def to_mermaid(model: dict, scope: str | None = None) -> str:
    """A flowchart of the whole model, or of one element, its descendants and their direct neighbours."""
    relations = model["relations"]
    if scope:
        relations = [r for r in relations if is_within(r["from"], scope) or is_within(r["to"], scope)]
    relations = relations[:MAX_EDGES]
    wanted = {end for r in relations for end in (r["from"], r["to"])}
    by_id = {el["id"]: el for el in model["elements"]}
    if scope:
        wanted |= {eid for eid in by_id if is_within(eid, scope)}
    else:
        wanted = set(by_id)
    shown = set()
    for eid in wanted:
        while eid and eid in by_id:
            shown.add(eid)
            eid = by_id[eid]["parent"]
    children: dict[str | None, list[str]] = {}
    for eid in sorted(shown):
        children.setdefault(by_id[eid]["parent"], []).append(eid)

    lines = ["flowchart LR"]

    def draw(eid: str, depth: int) -> None:
        pad = "  " * depth
        title = _label(by_id[eid]["title"] or eid)
        if children.get(eid):
            lines.append(f'{pad}subgraph {_node(eid)}["{title}"]')
            for child in children[eid]:
                draw(child, depth + 1)
            lines.append(f"{pad}end")
        else:
            lines.append(f'{pad}{_node(eid)}["{title}"]')

    for top in children.get(None, []):
        draw(top, 1)
    for r in relations:
        if r["from"] in shown and r["to"] in shown:
            arrow = "-->" if r["verified"] in FACTS else "-.->"
            label = _label(r["title"] or r["kind"])
            lines.append(f'  {_node(r["from"])} {arrow}|"{label}"| {_node(r["to"])}')
    if len(model["relations"]) > MAX_EDGES and not scope:
        lines.append(f"  %% {len(model['relations']) - MAX_EDGES} more relations not drawn; export one element with --element")
    return "\n".join(lines) + "\n"
