"""Runtime evidence: what was seen happening, read from saved exports and never from a live system.

  runtime:
    jaeger: runtime/dependencies.json    # Jaeger `/api/dependencies`: [{parent, child, callCount}]
    prometheus: runtime/servicegraph.json  # a Prometheus query result with two labels (Tempo service graphs)
    prometheus_labels: [client, server]  # default; any metric with a caller label and a callee label works
    hubble: runtime/flows.jsonl          # `hubble observe -o json`, one flow per line
    edges: runtime/edges.json            # the plain format: [{from, to, count, last_seen}], or the same as CSV
    names: {notes-api: lab.notes_api}    # runtime name -> element id, for names no source knows
    ignore: [user, "otel-*"]             # names that are not part of the system (fnmatch patterns)
    window: 7d                           # what the exports cover; only used in messages
    silent: true                         # default: report modelled relations the exports did not see

An export only proves what it saw. A relation the export confirms becomes a fact (`observed`); traffic no source
explains is added to the map and reported; a modelled relation that an instrumented caller never made in the window
is reported as silent. An edge between two services explains the relations of what is inside them (a workflow, a
job) without proving any of them: those keep their trust level. Names are resolved like URLs are: `names`, then the endpoints table, service names and
external domains. Only the two names, a count and a date are ever kept from an export.
"""
from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from fnmatch import fnmatch

from .collectors import run_source
from .config import Config
from .model import CLAIMS, Graph, is_within
from .resolve import Resolver

FORMATS = ("jaeger", "prometheus", "hubble", "edges")
MAX_NAME = 200
TRAFFIC_VERDICTS = {"FORWARDED", "REDIRECTED", "TRANSLATED"}
SILENT_EXEMPT_KINDS = {"depends"}
_NAME_OK = re.compile(r"^[\w.:\-/\[\]]+$")


@dataclass
class Edge:
    src: list[str]            # candidate names for the caller, most specific first
    dst: list[str]
    count: int
    last_seen: str = ""
    source: str = ""


@dataclass
class Stats:
    sources: list[str] = field(default_factory=list)
    edges: int = 0
    explained: int = 0
    unexplained: int = 0
    unresolved: int = 0
    checkable: int = 0
    silent: int = 0
    seen_elements: set[str] = field(default_factory=set)
    callers: set[str] = field(default_factory=set)

    def to_json(self) -> dict:
        resolved = self.explained + self.unexplained
        return {"sources": sorted(self.sources), "edges": self.edges, "explained": self.explained,
                "unexplained": self.unexplained, "unresolved": self.unresolved,
                "explained_pct": round(self.explained * 100 / resolved, 1) if resolved else None,
                "checkable": self.checkable, "silent": self.silent}


def _iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).replace(microsecond=0).isoformat()


def _count(value) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    return int(number) if number == number and 0 < number < 1e15 else 0


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def parse_jaeger(text: str, source: str) -> list[Edge]:
    doc = json.loads(text)
    rows = doc.get("data") if isinstance(doc, dict) else doc
    if not isinstance(rows, list):
        raise ValueError("expected a list of {parent, child, callCount} (or that list under `data`)")
    out = []
    for row in rows:
        if isinstance(row, dict) and _text(row.get("parent")) and _text(row.get("child")):
            count = _count(row.get("callCount"))
            if count:
                out.append(Edge([row["parent"].strip()], [row["child"].strip()], count, "", source))
    return out


def parse_prometheus(text: str, source: str, labels: tuple[str, str]) -> list[Edge]:
    doc = json.loads(text)
    result = (doc.get("data") or {}).get("result") if isinstance(doc, dict) else None
    if not isinstance(result, list):
        raise ValueError("expected a Prometheus query response with data.result")
    out = []
    for series in result:
        if not isinstance(series, dict) or not isinstance(series.get("metric"), dict):
            continue
        src, dst = _text(series["metric"].get(labels[0])), _text(series["metric"].get(labels[1]))
        samples = [series["value"]] if "value" in series else (series.get("values") or [])
        seen = [(s[0], _count(s[1])) for s in samples if isinstance(s, list) and len(s) == 2 and _count(s[1])]
        if src and dst and seen:
            stamp = max(s[0] for s in seen)
            last = _iso(stamp) if isinstance(stamp, (int, float)) and 0 < stamp < 1e11 else ""
            out.append(Edge([src], [dst], max(s[1] for s in seen), last, source))
    return out


def _endpoint_names(end, extra: list) -> list[str]:
    """Names for one side of a Hubble flow: workload (with and without namespace), pod, then DNS names."""
    end = end if isinstance(end, dict) else {}
    namespace = _text(end.get("namespace"))
    workloads = end.get("workloads") if isinstance(end.get("workloads"), list) else []
    base = next((_text(w.get("name")) for w in workloads if isinstance(w, dict) and _text(w.get("name"))), "")
    base = base or _text(end.get("pod_name"))
    names = [f"{base}.{namespace}", base] if base and namespace else [base] if base else []
    return names + [_text(n) for n in extra if _text(n)]


def parse_hubble(text: str, source: str) -> list[Edge]:
    """One JSON object per line; only forwarded request flows count, replies and drops do not."""
    totals: dict[tuple, Edge] = {}
    parsed = 0
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        flow = record.get("flow", record) if isinstance(record, dict) else None
        if not isinstance(flow, dict) or "verdict" not in flow:
            continue
        parsed += 1
        if flow.get("verdict") not in TRAFFIC_VERDICTS or flow.get("is_reply") is True:
            continue
        ip = flow.get("IP") if isinstance(flow.get("IP"), dict) else {}
        src = _endpoint_names(flow.get("source"), flow.get("source_names") or [])
        dst = _endpoint_names(flow.get("destination"), flow.get("destination_names") or [])
        src = src or [_text(ip.get("source"))]
        dst = dst or [_text(ip.get("destination"))]
        if not src[0] or not dst[0]:
            continue
        key = (tuple(src), tuple(dst))
        edge = totals.setdefault(key, Edge(src, dst, 0, "", source))
        edge.count += 1
        edge.last_seen = max(edge.last_seen, _text(flow.get("time") or record.get("time"))[:19])
    if not parsed:
        raise ValueError("no Hubble flow found (expected one JSON object with `flow.verdict` per line)")
    return list(totals.values())


def parse_edges(text: str, source: str) -> list[Edge]:
    if text.lstrip().startswith(("[", "{")):
        doc = json.loads(text)
        rows = doc.get("edges") if isinstance(doc, dict) else doc
    else:
        rows = list(csv.DictReader(io.StringIO(text)))
    if not isinstance(rows, list):
        raise ValueError("expected a list of {from, to, count, last_seen}")
    out = []
    for row in rows:
        if isinstance(row, dict) and _text(row.get("from")) and _text(row.get("to")):
            count = _count(row.get("count", 1))
            if count:
                out.append(Edge([row["from"].strip()], [row["to"].strip()], count, _text(row.get("last_seen")), source))
    return out


def read(cfg: Config, g: Graph) -> list[Edge]:
    """Parse every configured export. A broken file marks its source failed and never stops the others."""
    spec = cfg.section("runtime", {})
    labels = tuple(spec.get("prometheus_labels") or ("client", "server"))
    parsers = {"jaeger": parse_jaeger, "hubble": parse_hubble, "edges": parse_edges,
               "prometheus": lambda text, source: parse_prometheus(text, source, labels)}
    edges: list[Edge] = []
    for fmt in FORMATS:
        if not spec.get(fmt):
            continue

        def load(fmt=fmt):
            paths = cfg.glob(str(spec[fmt]))
            if not paths:
                raise FileNotFoundError(f"no file matches {spec[fmt]}")
            found = [e for path in paths for e in parsers[fmt](path.read_text(encoding="utf-8", errors="replace"), fmt)]
            edges.extend(found)
            return len(found)
        run_source(cfg, g, f"runtime:{fmt}", load)
    return edges


def _resolve(names: list[str], table: dict[str, str], resolver: Resolver, elements: dict) -> str | None:
    for name in names:
        target = table.get(name) or table.get(name.lower()) or resolver.host(name)
        if target is None and name in elements:
            target = name
        if target in elements:
            return target
    return None


def _label(name: str) -> str:
    """A runtime name as it may be shown: bounded, and nothing that is not a plain host-like token."""
    name = name[:MAX_NAME]
    return name if _NAME_OK.match(name) else "(unprintable name)"


def _covers(relation_end: str, seen: str) -> bool:
    return is_within(relation_end, seen) or is_within(seen, relation_end)


def apply(cfg: Config, g: Graph, resolver: Resolver, edges: list[Edge]) -> Stats:
    """Fold runtime edges into the graph: confirm, add, and report what stayed silent."""
    spec = cfg.section("runtime", {})
    table = {str(k): str(v) for k, v in (spec.get("names") or {}).items()}
    table.update({k.lower(): v for k, v in table.items()})
    ignore = [str(p) for p in (spec.get("ignore") or [])]
    window = str(spec.get("window") or "the export window")
    stats = Stats(sources=sorted({e.source for e in edges}))

    merged: dict[tuple[str, str], Edge] = {}
    unresolved: dict[str, int] = {}
    for edge in edges:
        if any(fnmatch(name, pattern) for name in edge.src + edge.dst for pattern in ignore):
            continue
        stats.edges += 1
        src, dst = (_resolve(side, table, resolver, g.elements) for side in (edge.src, edge.dst))
        for names, target in ((edge.src, src), (edge.dst, dst)):
            if target is None:
                unresolved[_label(names[-1])] = unresolved.get(_label(names[-1]), 0) + edge.count
        if src is None or dst is None:
            stats.unresolved += 1
            continue
        stats.seen_elements.update((src, dst))
        stats.callers.add(src)
        if src == dst or is_within(src, dst) or is_within(dst, src):
            stats.edges -= 1
            continue
        known = merged.setdefault((src, dst), Edge([src], [dst], 0, "", edge.source))
        known.count += edge.count
        known.last_seen = max(known.last_seen, edge.last_seen)
    for name, count in sorted(unresolved.items()):
        g.note("observed_unresolved", name, f"seen at runtime ({count} calls); add it to runtime.names, endpoints or externals")

    static = list(g.relations)
    confirmed: set[int] = set()
    for (src, dst), edge in sorted(merged.items()):
        record = {"count": edge.count, "last_seen": edge.last_seen, "source": edge.source}
        matches = [r for r in static if _covers(r["from"], src) and _covers(r["to"], dst)]
        if matches:
            stats.explained += 1
            for r in matches:
                confirmed.add(id(r))
                # Only an edge at least as specific as the relation proves it. `n8n -> telegram` explains the
                # traffic of every workflow that notifies Telegram, and proves none of them in particular.
                if is_within(src, r["from"]) and is_within(dst, r["to"]):
                    r["runtime"] = record
                    if r["verified"] in CLAIMS:
                        r.update(verified="observed", evidence=_evidence(edge))
            continue
        stats.unexplained += 1
        rel = g.rel(src, dst, "calls", "observed traffic", f"runtime:{edge.source}", evidence=_evidence(edge),
                    verified="observed")
        if rel is not None:
            rel["runtime"] = record
        g.note("observed_unmodeled", f"{src} -> {dst}",
               f"{edge.count} calls seen by {edge.source}; no source or config explains them")

    if spec.get("silent", True):
        stopped = {eid for eid, el in g.elements.items() if "stopped" in el["tags"]}
        for r in static:
            if r["kind"] in SILENT_EXEMPT_KINDS or r["from"] in stopped or r["to"] in stopped:
                continue
            caller = next((c for c in sorted(stats.callers) if is_within(r["from"], c)), None)
            # A call that never leaves the instrumented element (one n8n workflow starting another) is invisible
            # to a service graph, so its absence proves nothing.
            if caller is None or is_within(r["to"], caller):
                continue
            stats.checkable += 1
            if id(r) not in confirmed:
                stats.silent += 1
                g.note("relation_silent", f"{r['from']} -> {r['to']}",
                       f"not seen in {window}, although other calls from {caller} were")
    return stats


def _evidence(edge: Edge) -> str:
    seen = f", last seen {edge.last_seen[:10]}" if edge.last_seen else ""
    return f"runtime: {edge.count} calls seen by {edge.source}{seen}"


def collect(cfg: Config, g: Graph, resolver: Resolver) -> Stats | None:
    """None when no runtime export is configured: the coverage report says so instead of showing 100%."""
    if not any(cfg.section("runtime", {}).get(fmt) for fmt in FORMATS):
        return None
    return apply(cfg, g, resolver, read(cfg, g))
