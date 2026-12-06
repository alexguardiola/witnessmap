"""The graph every collector fills, and model.json, the format everything else reads.

model.json (schema_version 2):
  schema_version  2
  generated       ISO 8601 time of the run
  sources         {name: {"ok": bool, "count": int, ...}} one entry per input
  elements[]      id, kind, title, parent, description, technology, tags[], metadata{}, links[], source
  relations[]     from, to, kind, title, technology, source, evidence, verified, kind_proof, runtime
  drift[]         kind, item, detail, accepted (reason, or null while open)
  coverage        how much of the map is fact, and how much of the observed traffic it explains (coverage.py)
  blind_spots[]   kind, item, detail: what this run could not see

Element ids are dotted paths (`host.service`); every part matches NAME_RE and `parent` is the id prefix.
`verified` says how a relation is known:
  config    read from configuration (compose, a workflow export, an inventory)
  code      declared by a person and found in the code the job runs, with file:line evidence
  observed  seen happening in a runtime export (traces, a service graph, network flows)
  attested  stated by a person, with a reason, and not seen in code
  declared  stated by a person and confirmed by nothing
Only config, code and observed count as facts; the other two are drawn dashed.
`runtime` is null, or {"count", "last_seen", "source"} when a runtime export saw the relation.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

SCHEMA_VERSION = 2
NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
TRUST = ("config", "code", "observed", "attested", "declared")
FACTS = frozenset({"config", "code", "observed"})
CLAIMS = ("attested", "declared")
KIND_PROOFS = ("matched", "neutral", "indirect", "attested", "contradicted")
# LikeC4 keywords cannot name an element; ident() suffixes them with "_" and validate_model refuses them.
RESERVED = frozenset("""
model views view specification extend element elements relationship relation dynamic deployment deploymentnode
instance instanceof include exclude with where of it this is not and or true false title description summary
technology link links metadata icon icons color shape border opacity size padding textsize iconcolor iconsize
iconposition multiple line head tail notation notes style styles tag tags kind group global autolayout rank
navigateto import from par parallel mode global predicate parent children ancestors descendants expanded
""".split())


def ident(text: str) -> str:
    """Turn any name into one id part: lowercase, [a-z0-9_], starting with a letter."""
    slug = re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")
    if not slug:
        return "x"
    slug = slug if slug[0].isalpha() else f"x_{slug}"
    return f"{slug}_" if slug.replace("_", "") in RESERVED else slug


def parent_of(element_id: str) -> str | None:
    return element_id.rsplit(".", 1)[0] if "." in element_id else None


def is_within(inner: str, outer: str) -> bool:
    """True when `inner` is `outer` or one of its descendants."""
    return inner == outer or inner.startswith(outer + ".")


def _rel_key(r: dict) -> tuple:
    return r["from"], r["to"], r["kind"], r["title"]


def _note_key(entry: dict) -> tuple:
    return entry["kind"], entry["item"], entry["detail"]


@dataclass
class Graph:
    elements: dict[str, dict] = field(default_factory=dict)
    relations: list[dict] = field(default_factory=list)
    drift: list[dict] = field(default_factory=list)
    sources: dict[str, dict] = field(default_factory=dict)
    coverage: dict = field(default_factory=dict)
    blind_spots: list[dict] = field(default_factory=list)
    _index: dict = field(default_factory=dict, init=False, repr=False, compare=False)

    def _lookup(self, name: str, items: list[dict], key) -> dict:
        """Entries of `items` grouped by `key`, so adding one is not a scan of all of them (a 40k-entry Compose
        environment took 20 s). Rebuilt when someone replaced the list or added to it directly."""
        cached = self._index.get(name)
        if cached is None or cached[0] is not items or cached[1] != len(items):
            groups: dict = {}
            for item in items:
                groups.setdefault(key(item), []).append(item)
            cached = self._index[name] = [items, len(items), groups]
        return cached[2]

    def _added(self, name: str, item: dict, key) -> None:
        cached = self._index[name]
        cached[1] += 1
        cached[2].setdefault(key(item), []).append(item)

    def add(self, element_id: str, kind: str, title: str, source: str, *, description: str = "",
            technology: str = "", tags=(), metadata: dict | None = None, links=()) -> dict:
        """Add an element, or merge into the one with the same id (tags and links unite, empty fields fill)."""
        el = self.elements.get(element_id)
        if el is None:
            el = self.elements[element_id] = {
                "id": element_id, "kind": kind, "title": title, "parent": parent_of(element_id),
                "description": description, "technology": technology, "tags": [], "metadata": {},
                "links": [], "source": source,
            }
        else:
            for key, value in (("description", description), ("technology", technology), ("title", title)):
                if value and not el[key]:
                    el[key] = value
        for tag in tags:
            if tag not in el["tags"]:
                el["tags"].append(tag)
        for link in links:
            if link not in el["links"]:
                el["links"].append(link)
        el["metadata"].update({k: v for k, v in (metadata or {}).items() if v is not None})
        return el

    def rel(self, src: str, dst: str, kind: str, title: str, source: str, *, technology: str = "",
            evidence: str = "", verified: str = "config", kind_proof: str | None = None) -> dict | None:
        """Add a relation. Self-edges and empty ends are ignored; the same edge twice keeps the stronger trust."""
        if not src or not dst or src == dst:
            return None
        if verified not in TRUST:
            raise ValueError(f"verified must be one of {TRUST}, got {verified!r}")
        same = self._lookup("relations", self.relations, _rel_key).get((src, dst, kind, title))
        if same:
            r = same[0]
            if TRUST.index(verified) < TRUST.index(r["verified"]):
                r.update(verified=verified, evidence=evidence or r["evidence"], source=source)
            return r
        r = {"from": src, "to": dst, "kind": kind, "title": title, "technology": technology, "source": source,
             "evidence": evidence, "verified": verified, "kind_proof": kind_proof, "runtime": None}
        self.relations.append(r)
        self._added("relations", r, _rel_key)
        return r

    def note(self, kind: str, item: str, detail: str = "") -> None:
        """Record something the map could not place. Nothing is ever dropped silently."""
        entry = {"kind": kind, "item": item, "detail": detail, "accepted": None}
        if entry not in self._lookup("drift", self.drift, _note_key).get(_note_key(entry), ()):
            self.drift.append(entry)
            self._added("drift", entry, _note_key)

    def blind(self, kind: str, item: str, detail: str = "") -> None:
        """Record something this run could not see at all, as opposed to drift, which it saw and could not place."""
        entry = {"kind": kind, "item": item, "detail": detail}
        if entry not in self._lookup("blind", self.blind_spots, _note_key).get(_note_key(entry), ()):
            self.blind_spots.append(entry)
            self._added("blind", entry, _note_key)

    def source(self, name: str, ok: bool, **info) -> None:
        self.sources[name] = {"ok": ok, **info}


def finalize(g: Graph, accepted: list[dict] | None = None) -> None:
    """Close the graph: create missing parents, drop edges that cannot be drawn, mark accepted drift."""
    for element_id in list(g.elements):
        parent = parent_of(element_id)
        while parent and parent not in g.elements:
            g.add(parent, "group", parent.rsplit(".", 1)[-1].replace("_", " "), "finalize")
            parent = parent_of(parent)
    kept = []
    for r in g.relations:
        missing = [end for end in (r["from"], r["to"]) if end not in g.elements]
        if missing:
            g.note("relation_to_unknown_element", f"{r['from']} -> {r['to']}", f"unknown: {', '.join(missing)}")
        elif is_within(r["from"], r["to"]) or is_within(r["to"], r["from"]):
            g.note("relation_parent_child", f"{r['from']} -> {r['to']}", "a parent and its child cannot be linked")
        else:
            kept.append(r)
    g.relations = kept
    for rule in accepted or []:
        hits = [d for d in g.drift if d["kind"] == rule.get("kind") and d["item"] == rule.get("item")]
        if not rule.get("reason"):
            g.note("accepted_without_reason", f"{rule.get('kind')}: {rule.get('item')}", "every accepted drift needs a reason")
        elif not hits:
            g.note("accepted_drift_stale", f"{rule.get('kind')}: {rule.get('item')}", "nothing matches it any more")
        for d in hits:
            if rule.get("reason"):
                d["accepted"] = rule["reason"]


def relation_counts(relations: list[dict]) -> dict:
    counts = {level: sum(1 for r in relations if r["verified"] == level) for level in TRUST}
    facts = sum(counts[level] for level in FACTS)
    total = len(relations)
    return {"total": total, **counts, "facts": facts, "fact_pct": round(facts * 100 / total, 1) if total else None}


def base_coverage(g: Graph) -> dict:
    """What every model can say about itself; coverage.compute adds runtime, health and the blind spots."""
    failed = sum(1 for info in g.sources.values() if not info.get("ok"))
    return {"relations": relation_counts(g.relations), "runtime": None, "health": None,
            "sources": {"ok": len(g.sources) - failed, "failed": failed}}


def to_json(g: Graph, generated: str | None = None) -> dict:
    stamp = generated or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    return {
        "schema_version": SCHEMA_VERSION,
        "generated": stamp,
        "sources": dict(sorted(g.sources.items())),
        "elements": [g.elements[k] for k in sorted(g.elements)],
        "relations": sorted(g.relations, key=lambda r: (r["from"], r["to"], r["kind"], r["title"])),
        "drift": sorted(g.drift, key=lambda d: (d["kind"], d["item"], d["detail"])),
        "coverage": g.coverage or base_coverage(g),
        "blind_spots": sorted(g.blind_spots, key=lambda b: (b["kind"], b["item"], b["detail"])),
    }


def open_drift(model: dict) -> list[dict]:
    return [d for d in model["drift"] if not d.get("accepted")]


def validate_model(model: dict, element_kinds: set[str], relation_kinds: set[str]) -> list[str]:
    """Every structural rule of model.json; an empty list means the model can be published."""
    errors: list[str] = []
    if model.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version must be {SCHEMA_VERSION}")
    for key in ("generated", "sources", "elements", "relations", "drift", "coverage", "blind_spots"):
        if key not in model:
            errors.append(f"missing key: {key}")
    if errors:
        return errors
    ids = set()
    for el in model["elements"]:
        eid = el.get("id", "")
        if eid in ids:
            errors.append(f"duplicate element id: {eid}")
        ids.add(eid)
        if not eid or not all(NAME_RE.match(part) for part in eid.split(".")):
            errors.append(f"bad element id: {eid!r}")
        elif any(part in RESERVED for part in eid.split(".")):
            errors.append(f"{eid}: a LikeC4 reserved word cannot be an id part (use ident() or add '_')")
        if el.get("parent") != parent_of(eid):
            errors.append(f"{eid}: parent must be {parent_of(eid)!r}")
        if el.get("kind") not in element_kinds:
            errors.append(f"{eid}: unknown element kind {el.get('kind')!r}")
        if not el.get("source"):
            errors.append(f"{eid}: empty source")
        for tag in el.get("tags", []):
            if not NAME_RE.match(tag):
                errors.append(f"{eid}: bad tag {tag!r}")
        for key, value in el.get("metadata", {}).items():
            if not isinstance(value, (str, int, float, bool)):
                errors.append(f"{eid}: metadata {key} must be a scalar")
    for r in model["relations"]:
        label = f"{r.get('from')} -> {r.get('to')}"
        for end in ("from", "to"):
            if r.get(end) not in ids:
                errors.append(f"{label}: unknown {end} element")
        if r.get("kind") not in relation_kinds:
            errors.append(f"{label}: unknown relation kind {r.get('kind')!r}")
        if r.get("verified") not in TRUST:
            errors.append(f"{label}: verified must be one of {', '.join(TRUST)}")
        if r.get("kind_proof") not in (None, *KIND_PROOFS):
            errors.append(f"{label}: bad kind_proof {r.get('kind_proof')!r}")
        if not r.get("source"):
            errors.append(f"{label}: empty source")
        seen = r.get("runtime")
        if seen is not None and not (isinstance(seen, dict) and isinstance(seen.get("count"), int)
                                     and isinstance(seen.get("last_seen"), str) and seen.get("source")):
            errors.append(f"{label}: runtime must be null or {{count, last_seen, source}}")
        if r.get("verified") == "observed" and not seen:
            errors.append(f"{label}: an observed relation needs its runtime record")
    if not isinstance(model["coverage"], dict) or "relations" not in model["coverage"]:
        errors.append("coverage: missing the relations block")
    for spot in model["blind_spots"]:
        if not (isinstance(spot, dict) and spot.get("kind") and spot.get("item")):
            errors.append("blind_spots: every entry needs kind and item")
    return errors


@dataclass
class Job:
    """A scheduled job found by a collector; the verifier reads the code its commands run."""
    id: str                # element id: <host>.jobs.<name>
    host: str
    name: str
    trigger: str           # "cron" or "timer"
    schedule: str
    commands: list[str]    # crontab command or the service's ExecStart lines, as written
    enabled: bool
    code_root: str         # directory the job's relative paths and ~ resolve against
    path_map: dict[str, str] = field(default_factory=dict)  # runtime path prefix -> local directory
    source_files: frozenset[str] = frozenset()  # resolved inputs a collector already reads: never this job's code
