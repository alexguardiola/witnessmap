"""Read-only questions over a loaded model.json: what is here, what depends on what, what is not seen.

Every function takes the model dict and returns JSON-serializable data of bounded size. No I/O.
A relation `A -> B` means A depends on B, so "who breaks if B stops" walks relations backwards.
Relations into the descendants of an element count as relations into the element.
Only `config`, `code` and `observed` relations are facts; v2 keys are read with `.get` so v1 models still answer.
"""
from __future__ import annotations

import re
from collections import deque
from datetime import datetime, timezone

FACT_LEVELS = frozenset({"config", "code", "observed"})
STRENGTH = {"declared": 0, "attested": 1, "observed": 2, "code": 3, "config": 4}
MAX_DEPTH = 6
MAX_RESULTS = 200
MAX_LIST = 100
DESCRIPTION_CHARS = 200


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, int(value)))


def _ancestors(element_id: str):
    """The id itself, then each parent up to the root."""
    while True:
        yield element_id
        if "." not in element_id:
            return
        element_id = element_id.rsplit(".", 1)[0]


def _within(inner: str, outer: str) -> bool:
    return inner == outer or inner.startswith(outer + ".")


def _elements(model: dict) -> dict[str, dict]:
    return {el["id"]: el for el in model.get("elements", [])}


def _unknown(element_id: str, known) -> dict:
    close = sorted(i for i in known if element_id.lower() in i.lower() or i.lower() in element_id.lower())[:8]
    return {"error": f"no element {element_id!r}", "did_you_mean": close}


def _weaker(a: str, b: str) -> str:
    return a if STRENGTH.get(a, -1) <= STRENGTH.get(b, -1) else b


def _relation(r: dict) -> dict:
    return {"from": r["from"], "to": r["to"], "kind": r.get("kind", ""), "title": r.get("title", ""),
            "verified": r.get("verified", ""), "evidence": r.get("evidence", ""),
            "kind_proof": r.get("kind_proof"), "runtime": r.get("runtime")}


def _short(element: dict) -> dict:
    return {"id": element["id"], "kind": element.get("kind", ""), "title": element.get("title", "")}


def overview(model: dict) -> dict:
    elements: dict[str, int] = {}
    for el in model.get("elements", []):
        elements[el.get("kind", "")] = elements.get(el.get("kind", ""), 0) + 1
    relations: dict[str, int] = {}
    for r in model.get("relations", []):
        relations[r.get("verified", "")] = relations.get(r.get("verified", ""), 0) + 1
    open_drift: dict[str, int] = {}
    for d in model.get("drift", []):
        if not d.get("accepted"):
            open_drift[d["kind"]] = open_drift.get(d["kind"], 0) + 1
    failed = sorted(name for name, info in model.get("sources", {}).items() if not info.get("ok"))
    return {"schema_version": model.get("schema_version"), "generated": model.get("generated", ""),
            "elements": dict(sorted(elements.items())), "relations": dict(sorted(relations.items())),
            "open_drift": dict(sorted(open_drift.items())), "coverage": model.get("coverage"),
            "blind_spots": len(model.get("blind_spots") or []), "failed_sources": failed}


def _score(el: dict, needle: str) -> tuple[int, list[str]]:
    eid, title = el["id"].lower(), str(el.get("title", "")).lower()
    score, fields = 0, []
    checks = (("id", eid == needle, 100), ("title", title == needle, 90),
              ("id", eid.rsplit(".", 1)[-1] == needle, 95), ("id", needle in eid, 60), ("title", needle in title, 50),
              ("technology", needle in str(el.get("technology", "")).lower(), 30),
              ("tags", any(needle in str(t).lower() for t in el.get("tags", [])), 25),
              ("description", needle in str(el.get("description", "")).lower(), 20))
    for name, hit, points in checks:
        if hit:
            score = max(score, points)
            if name not in fields:
                fields.append(name)
    return score, fields


def search(model: dict, text: str, kind: str | None = None, limit: int = 20) -> list[dict]:
    needle = str(text).strip().lower()
    if not needle:
        return []
    hits = []
    for el in model.get("elements", []):
        if kind and el.get("kind") != kind:
            continue
        score, fields = _score(el, needle)
        if score:
            hits.append((-score, el["id"], el, fields))
    hits.sort(key=lambda h: h[:2])
    return [{**_short(el), "description": str(el.get("description", ""))[:DESCRIPTION_CHARS], "matched": fields}
            for _, _, el, fields in hits[:_clamp(limit, 1, MAX_LIST)]]


def _mentions(entry: dict, element_id: str) -> bool:
    tokens = re.findall(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*", f"{entry.get('item', '')} {entry.get('detail', '')}")
    return element_id in tokens


def element(model: dict, element_id: str) -> dict:
    elements = _elements(model)
    if element_id not in elements:
        return _unknown(element_id, elements)
    children = sorted(i for i, el in elements.items() if el.get("parent") == element_id)
    sides = {}
    for key, end, other in (("out", "from", "to"), ("in", "to", "from")):
        rows = []
        for r in model.get("relations", []):
            if _within(r[end], element_id):
                row = _relation(r)
                if r[end] != element_id:
                    row["via_descendant"] = r[end]
                rows.append(row)
        sides[key] = rows[:MAX_LIST]
        sides[f"{key}_truncated"] = len(rows) > MAX_LIST
    drift = [d for d in model.get("drift", []) if _mentions(d, element_id)]
    return {"element": elements[element_id], "children": children, "out": sides["out"], "in": sides["in"],
            "truncated": sides["out_truncated"] or sides["in_truncated"], "drift": drift[:MAX_LIST]}


def _incoming_index(model: dict, facts_only: bool) -> dict[str, list[dict]]:
    """Relations keyed by every ancestor of their target: index[X] holds those into X or its descendants."""
    index: dict[str, list[dict]] = {}
    for r in model.get("relations", []):
        if facts_only and r.get("verified") not in FACT_LEVELS:
            continue
        for anc in _ancestors(r["to"]):
            index.setdefault(anc, []).append(r)
    return index


def impact(model: dict, element_id: str, depth: int = 3, facts_only: bool = False) -> dict:
    elements = _elements(model)
    if element_id not in elements:
        return _unknown(element_id, elements)
    depth = _clamp(depth, 1, MAX_DEPTH)
    index = _incoming_index(model, facts_only)
    seen = {element_id}
    levels: list[dict] = []
    frontier = [(element_id, [element_id], "config")]
    count, truncated = 0, False
    for level in range(1, depth + 1):
        nxt, entries = [], []
        for node, path, weakest in frontier:
            for r in index.get(node, []):
                src = r["from"]
                if src in seen or _within(src, element_id):
                    continue
                if count >= MAX_RESULTS:
                    truncated = True
                    continue
                seen.add(src)
                count += 1
                new_path = [src, r["to"], *path[1:]] if r["to"] != node else [src, *path]
                trust = _weaker(weakest, r.get("verified", "declared"))
                entries.append({**_short(elements.get(src, {"id": src})), "via": _relation(r), "path": new_path,
                                "weakest": trust})
                nxt.append((src, new_path, trust))
        if not entries:
            break
        levels.append({"level": level, "affected": entries})
        frontier = nxt
    relies = {}
    for r in model.get("relations", []):
        if _within(r["from"], element_id) and not _within(r["to"], element_id):
            if not facts_only or r.get("verified") in FACT_LEVELS:
                relies.setdefault(r["to"], r)
    relies_on = [{**_short(elements.get(t, {"id": t})), "verified": r.get("verified", ""), "kind": r.get("kind", "")}
                 for t, r in sorted(relies.items())][:MAX_LIST]
    return {"element": element_id, "depth": depth, "facts_only": facts_only, "levels": levels,
            "affected_count": count, "truncated": truncated, "relies_on": relies_on}


def drift(model: dict, kind: str | None = None, include_accepted: bool = False, limit: int = 100) -> dict:
    entries = [d for d in model.get("drift", []) if (include_accepted or not d.get("accepted"))
               and (kind is None or d.get("kind") == kind)]
    cap = _clamp(limit, 1, MAX_LIST)
    return {"total": len(entries), "entries": entries[:cap], "truncated": len(entries) > cap}


def coverage(model: dict) -> dict:
    if "coverage" not in model:
        return {"available": False, "reason": "model.json is schema v1 and has no coverage; regenerate it with "
                                              "a newer witnessmap"}
    spots = model.get("blind_spots") or []
    return {"available": True, "coverage": model["coverage"], "blind_spots": spots[:MAX_RESULTS],
            "blind_spots_total": len(spots), "truncated": len(spots) > MAX_RESULTS}


def path(model: dict, src: str, dst: str, max_hops: int = 6) -> dict:
    elements = _elements(model)
    for end in (src, dst):
        if end not in elements:
            return _unknown(end, elements)
    max_hops = _clamp(max_hops, 1, 12)
    out: dict[str, list[dict]] = {}
    for r in model.get("relations", []):
        out.setdefault(r["from"], []).append(r)
    starts = [i for i in elements if _within(i, src)] or [src]
    prev: dict[str, tuple[str, dict] | None] = {s: None for s in starts}
    queue = deque((s, 0) for s in starts)
    goal = None
    while queue and goal is None:
        node, hops = queue.popleft()
        if hops >= max_hops:
            continue
        for r in out.get(node, []):
            nxt = r["to"]
            if nxt in prev:
                continue
            prev[nxt] = (node, r)
            if _within(nxt, dst):
                goal = nxt
                break
            queue.append((nxt, hops + 1))
    if goal is None:
        return {"found": False, "src": src, "dst": dst, "hops": [], "elements": [], "weakest": None}
    rels, node = [], goal
    while prev[node] is not None:
        node, r = prev[node][0], prev[node][1]
        rels.append(r)
    rels.reverse()
    weakest = "config"
    for r in rels:
        weakest = _weaker(weakest, r.get("verified", "declared"))
    return {"found": True, "src": src, "dst": dst, "hops": [_relation(r) for r in rels],
            "elements": [rels[0]["from"], *[r["to"] for r in rels]], "weakest": weakest}


def staleness(model: dict, now: datetime | None = None, max_age_hours: float = 48) -> dict | None:
    stamp = model.get("generated", "")
    try:
        generated = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return {"stale": True, "generated": stamp, "reason": f"generated time {stamp!r} is unparseable"}
    if generated.tzinfo is None:
        generated = generated.replace(tzinfo=timezone.utc)
    age = ((now or datetime.now(timezone.utc)) - generated).total_seconds() / 3600
    if age <= max_age_hours:
        return None
    return {"stale": True, "generated": stamp, "age_hours": round(age, 1),
            "reason": f"map is {age:.0f} h old (limit {max_age_hours:g} h); regenerate it"}
