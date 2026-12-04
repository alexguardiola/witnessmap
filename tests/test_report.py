import re
import time
from html.parser import HTMLParser

import pytest

from witnessmap.report import render

VOID = {"meta", "link", "br", "hr", "img", "input", "path", "rect", "circle", "line", "use"}


class Probe(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack, self.errors, self.tags, self.attrs, self.text = [], [], [], [], []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attrs.append((tag, dict(attrs)))
        if tag not in VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.tags.append(tag)
        self.attrs.append((tag, dict(attrs)))

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"unbalanced </{tag}> with {self.stack[-3:]}")
        else:
            self.stack.pop()

    def handle_data(self, data):
        self.text.append(data)


def probe(html: str) -> Probe:
    p = Probe()
    p.feed(html)
    p.close()
    return p


def el(i, title="Service", kind="service", **meta):
    return {"id": f"h.s{i}", "kind": kind, "title": title, "parent": "h", "description": "", "technology": "",
            "tags": [], "metadata": meta, "links": [], "source": "compose"}


def rel(i, verified="config", runtime=None):
    return {"from": f"h.s{i}", "to": f"h.s{i + 1}", "kind": "calls", "title": "", "technology": "", "source": "compose",
            "evidence": "", "verified": verified, "kind_proof": None, "runtime": runtime}


def v2(**over):
    model = {
        "schema_version": 2, "generated": "2026-12-04T10:00:00+00:00",
        "sources": {"compose": {"ok": True, "count": 5}, "crontab": {"ok": False, "count": 0, "error": "no such file"}},
        "elements": [el(1, "Notes API"), el(2, "Backup job", "job", health="down", last_run="2026-12-01T03:00:00Z"),
                     el(3, "Sync", "job", health="late", last_run="2026-12-03T03:00:00Z")],
        "relations": [rel(1), rel(2, "code"), rel(3, "observed", {"count": 4, "last_seen": "", "source": "otel"}),
                      rel(4, "attested"), rel(5, "declared")],
        "drift": [{"kind": "relation_silent", "item": "h.s1 -> h.s2", "detail": "no traffic", "accepted": None},
                  {"kind": "observed_unresolved", "item": "ghost -> h.s1", "detail": "7 calls", "accepted": None},
                  {"kind": "stale", "item": "old", "detail": "", "accepted": "known"}],
        "blind_spots": [{"kind": "no_collector", "item": "k8s cluster", "detail": "not read"},
                        {"kind": "no_collector", "item": "lambda", "detail": ""}],
        "coverage": {"relations": {"total": 5, "config": 1, "code": 1, "observed": 1, "attested": 1, "declared": 1,
                                   "facts": 3, "fact_pct": 60},
                     "runtime": {"sources": ["otel"], "edges": 10, "explained": 6, "unexplained": 2, "unresolved": 2,
                                 "explained_pct": 60, "checkable": 4, "silent": 1},
                     "health": {"up": 3, "late": 1, "down": 1, "never": 0, "unknown": 0},
                     "sources": {"ok": 1, "failed": 1}},
    }
    model.update(over)
    return model


def v1():
    m = v2(schema_version=1)
    for k in ("coverage", "blind_spots"):
        m.pop(k)
    for r in m["relations"]:
        r.pop("runtime")
        if r["verified"] == "observed":
            r["verified"] = "config"
    return m


def empty():
    return {"schema_version": 2, "generated": "2026-12-04T10:00:00+00:00", "sources": {}, "elements": [],
            "relations": [], "drift": []}


def test_renders_the_sections_and_figures():
    html = render(v2(), "acorn", "map/index.html")
    for needle in ("acorn", "How each relation is known", "Blind spots", "Open drift", "Sources", "Runtime evidence",
                   "Health", "Backup job", "no such file", "60%", 'href="map/index.html"', "k8s cluster"):
        assert needle in html
    assert "3 of 5 relations are facts" in html


def test_hostile_strings_never_become_markup():
    evil = ['<script>alert(1)</script>', '"><img src=x onerror=alert(2)>', "</script><!--", "' onmouseover='x"]
    model = v2()
    model["elements"][0]["title"] = evil[0]
    model["elements"][1]["title"] = evil[1]
    model["blind_spots"][0].update(item=evil[2], detail=evil[3])
    model["drift"][0].update(kind=evil[1], item=evil[0], detail=evil[2])
    model["sources"][evil[1]] = {"ok": False, "count": 1, "error": evil[0]}
    html = render(model, evil[0], None)
    p = probe(html)
    assert p.tags.count("script") == 1 and "img" not in p.tags
    for _, attrs in p.attrs:
        assert not any(k.startswith("on") for k in attrs)
    assert "<script>alert" not in html and "<!--" not in html
    assert not p.errors


def test_hostile_map_href_is_escaped():
    html = render(v2(), "p", '"><img src=x>')
    assert "img" not in probe(html).tags


def test_no_external_requests():
    html = render(v2(), "acorn", None)
    assert not re.search(r"https?://", html)
    assert not re.search(r"\b(src|href)\s*=", html)
    assert "@import" not in html and "url(" not in html


def test_deterministic():
    assert render(v2(), "a", "x.html") == render(v2(), "a", "x.html")


def test_well_formed_page():
    html = render(v2(), "acorn", None)
    p = probe(html)
    assert not p.errors and not p.stack
    assert html.startswith("<!doctype html>") and '<html lang="en"' in html
    assert p.tags.count("h1") == 1 and "<title>" in html.split("</head>")[0]
    for tag in ("header", "main", "footer"):
        assert tag in p.tags
    th = [a for t, a in p.attrs if t == "th"]
    assert th and all(a.get("scope") for a in th)
    svgs = [a for t, a in p.attrs if t == "svg"]
    assert svgs and all(a.get("role") == "img" and a.get("aria-label") for a in svgs)


def test_readable_without_js():
    html = render(v2(), "acorn", None)
    assert "hidden" not in " ".join(re.findall(r"<tr[^>]*>", html))
    assert "stale" in html and "relation_silent" in html


def test_v1_model_degrades_explicitly():
    html = render(v1(), "acorn", None)
    assert html.count("not available in this model") >= 3
    assert not probe(html).errors
    assert "No blind spots reported" not in html


def test_runtime_not_measured():
    m = v2()
    m["coverage"]["runtime"] = None
    m["coverage"]["health"] = None
    html = render(m, "acorn", None)
    assert "not measured: no runtime evidence configured" in html


def test_empty_blind_spots_say_so():
    m = v2(blind_spots=[])
    assert "No blind spots reported" in render(m, "acorn", None)


def test_empty_model():
    html = render(empty(), "acorn", None)
    assert not probe(html).errors and "<h1" in html


def test_large_model_is_fast_and_small():
    m = v2()
    m["relations"] = [rel(i, "observed" if i % 3 == 0 else "config", {"count": 1, "last_seen": "", "source": "x"})
                      for i in range(5000)]
    m["drift"] = [{"kind": ["relation_silent", "observed_unresolved", "x"][i % 3], "item": f"i{i}", "detail": "d" * 50,
                   "accepted": None} for i in range(2000)]
    start = time.perf_counter()
    html = render(m, "acorn", None)
    assert time.perf_counter() - start < 1
    assert len(html.encode()) < 2_000_000
    assert "more" in html
