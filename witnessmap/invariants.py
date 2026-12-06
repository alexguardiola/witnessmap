"""Rules a generated model must keep: a run that loses half the map should fail, not publish.

  invariants:
    min_counts: {job: 2, elements: 10, relations: 5}   # per element kind, or all elements / relations
    must_have: [{from: lab.jobs.backup, to: lab.db}, {element: lab.api}]
    sources_nonempty: true                              # default: every source ran and found something
    max_drop_pct: 30                                    # default: elements or relations vs the previous model
    min_fact_pct: 80                                    # share of relations that are facts (config, code, observed)
    min_explained_pct: 70                               # share of observed runtime traffic the map explains
    max_blind_spots: 5                                  # a map that sees too little should not be published
"""
from __future__ import annotations

import re


def _error_class(error) -> str:
    """` (JSONDecodeError)` for `JSONDecodeError: ...`. Only the class: the message may quote the file it choked on,
    and this text goes to the terminal and to rejected.json."""
    m = re.match(r"^([A-Za-z_]\w*(?:Error|Exception|Warning))\b", str(error or ""))
    return f" ({m.group(1)})" if m else ""


def check_invariants(model: dict, rules: dict | None, previous: dict | None) -> list[str]:
    """Human-readable failures; an empty list means the model passes. Messages never quote source details."""
    rules = rules or {}
    failures: list[str] = []
    elements, relations = model.get("elements", []), model.get("relations", [])

    kinds: dict[str, int] = {}
    for el in elements:
        kinds[el.get("kind", "")] = kinds.get(el.get("kind", ""), 0) + 1
    counts = {**kinds, "elements": len(elements), "relations": len(relations)}
    for name, needed in (rules.get("min_counts") or {}).items():
        have = counts.get(name, 0)
        if have < needed:
            failures.append(f"min_counts.{name}: found {have}, need at least {needed}")

    ids = {el.get("id") for el in elements}
    pairs = {(r.get("from"), r.get("to")) for r in relations}
    for item in rules.get("must_have") or []:
        if "element" in item:
            if item["element"] not in ids:
                failures.append(f"must_have: element {item['element']} is missing")
        elif (item.get("from"), item.get("to")) not in pairs:
            failures.append(f"must_have: relation {item.get('from')} -> {item.get('to')} is missing")

    if rules.get("sources_nonempty", True):
        for name, info in sorted((model.get("sources") or {}).items()):
            if not info.get("ok", True):
                failures.append(f"source {name} failed" + _error_class(info.get("error")))
            elif info.get("count") == 0:
                failures.append(f"source {name} found nothing")

    cover = model.get("coverage") or {}
    counts, seen = cover.get("relations") or {}, cover.get("runtime") or {}
    resolved = (seen.get("explained") or 0) + (seen.get("unexplained") or 0)
    for rule, part, whole, label in (
            ("min_fact_pct", counts.get("facts") or 0, counts.get("total") or 0, "of the relations are facts"),
            ("min_explained_pct", seen.get("explained") or 0, resolved, "of the observed traffic is explained")):
        if rules.get(rule) is None:
            continue
        if not whole:
            failures.append(f"{rule}: not measurable in this run")
        elif part * 100 / whole < rules[rule]:      # the exact share, not the rounded one that is displayed
            failures.append(f"{rule}: {round(part * 100 / whole, 1):g}% {label}, need at least {rules[rule]:g}%")
    spots = len(model.get("blind_spots") or [])
    if rules.get("max_blind_spots") is not None and spots > rules["max_blind_spots"]:
        failures.append(f"max_blind_spots: {spots} blind spots, at most {rules['max_blind_spots']:g} allowed")

    if previous is not None:
        limit = rules.get("max_drop_pct", 30)
        for label, now, before in (("elements", len(elements), len(previous.get("elements", []))),
                                   ("relations", len(relations), len(previous.get("relations", [])))):
            if before and (before - now) * 100 / before > limit:
                failures.append(f"{label} dropped {round((before - now) * 100 / before)}% "
                                f"({before} -> {now}), more than the {limit}% allowed")
    return failures
