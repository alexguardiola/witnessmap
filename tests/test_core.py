import json

import pytest

from witnessmap.config import check
from witnessmap.emit import default_spec, emit_model, emit_views, q, spec_kinds
from witnessmap.model import Graph, finalize, ident, open_drift, to_json, validate_model
from witnessmap.redact import leaked, redact
from witnessmap.resolve import Resolver

KINDS = spec_kinds(default_spec())


def small_graph():
    g = Graph()
    g.add("lab", "host", "Lab", "t")
    g.add("lab.api", "service", "API", "t", tags=["area_web"])
    g.add("lab.db", "datastore", "DB", "t")
    g.rel("lab.api", "lab.db", "writes", "notes", "t")
    g.source("t", True, count=3)
    return g


def test_ident_makes_valid_parts():
    assert ident("Daily Report.sh") == "daily_report_sh"
    assert ident("7zip") == "x_7zip"
    assert ident("---") == "x"


def test_add_merges_and_rel_keeps_stronger_trust():
    g = small_graph()
    g.add("lab.api", "service", "Other", "t2", tags=["area_web", "web"], description="filled")
    assert g.elements["lab.api"]["title"] == "API"
    assert g.elements["lab.api"]["tags"] == ["area_web", "web"]
    assert g.elements["lab.api"]["description"] == "filled"
    g.rel("lab.api", "lab.db", "reads", "x", "r", verified="declared")
    g.rel("lab.api", "lab.db", "reads", "x", "r", verified="code", evidence="a.py:1: x")
    assert [r["verified"] for r in g.relations if r["kind"] == "reads"] == ["code"]
    assert g.rel("lab.api", "lab.api", "calls", "self", "t") is None


def test_finalize_creates_parents_and_drops_bad_edges():
    g = small_graph()
    g.add("lab.jobs.backup", "job", "backup", "t")
    g.rel("lab.api", "ghost", "calls", "", "t")
    g.rel("lab", "lab.api", "calls", "", "t")
    finalize(g)
    assert g.elements["lab.jobs"]["kind"] == "group"
    kinds = {d["kind"] for d in g.drift}
    assert {"relation_to_unknown_element", "relation_parent_child"} <= kinds
    assert all(r["to"] != "ghost" for r in g.relations)


def test_accepted_drift_needs_a_reason_and_goes_stale():
    g = small_graph()
    g.note("touches_candidate", "a -> b")
    finalize(g, [{"kind": "touches_candidate", "item": "a -> b", "reason": "health check"},
                 {"kind": "touches_candidate", "item": "gone", "reason": "old"},
                 {"kind": "x", "item": "y"}])
    model = to_json(g)
    assert [d["item"] for d in open_drift(model) if d["kind"] == "touches_candidate"] == []
    kinds = {d["kind"] for d in open_drift(model)}
    assert {"accepted_drift_stale", "accepted_without_reason"} <= kinds


def test_validate_model_accepts_good_and_names_each_error():
    g = small_graph()
    finalize(g)
    model = to_json(g)
    assert validate_model(model, *KINDS) == []
    bad = json.loads(json.dumps(model))
    bad["elements"][0]["kind"] = "spaceship"
    bad["elements"].append(dict(bad["elements"][1]))
    bad["relations"][0]["verified"] = "vibes"
    errors = validate_model(bad, *KINDS)
    assert any("spaceship" in e for e in errors)
    assert any("duplicate element id" in e for e in errors)
    assert any("verified must be" in e for e in errors)


def test_emitter_escapes_and_dashes_unproven_relations():
    g = small_graph()
    g.add("lab.evil", "service", "it's​ \\ odd", "t")
    g.rel("lab.evil", "lab.db", "reads", "", "registry", verified="declared")
    finalize(g)
    text = emit_model(to_json(g))
    assert "'it\\'s  \\\\ odd'" in text
    declared = text.split("lab.evil -[reads]-> lab.db")[1].split("\n  }")[0]
    assert "line dashed" in declared and "(unverified)" in declared
    proven = text.split("lab.api -[writes]-> lab.db")[1].split("\n  }")[0]
    assert "line dashed" not in proven
    assert q("a\nb") == "'a b'"


def test_views_cover_hosts_areas_and_unproven():
    g = small_graph()
    finalize(g)
    views = emit_views(to_json(g))
    assert "view lab of lab" in views and "view area_web" in views and "view unproven" in views


def test_redact_strips_secrets_and_paths():
    line = 'curl -H "Authorization: Bearer abc.def" "http://api:8080/x?token=1" /webhook/9f8e7d password=hunter22'
    out = redact(line)
    for secret in ("abc.def", "token=1", "9f8e7d", "hunter22"):
        assert secret not in out
    assert "http://api:8080/x?…" in out
    long = "echo " + "word " * 60
    assert redact(long).endswith("…") and len(redact(long)) == 120
    assert leaked("model with s3cr3t-value-123", ["s3cr3t-value-123", "short"]) == [0]


def test_resolver_order_and_domains():
    r = Resolver({"192.0.2.10:11434": "gpu.ollama"})
    r.add_name("api", "lab.api")
    r.add_domain("telegram.org", "telegram")
    assert r.host("192.0.2.10:11434") == "gpu.ollama"
    assert r.url("http://api:8080/notes?id=1") == ("lab.api", "api:8080")
    assert r.url("https://api.telegram.org/bot/x")[0] == "telegram"
    assert r.host("unknown.example") is None


@pytest.mark.parametrize("data,needle", [
    ({}, "project"),
    ({"project": "p", "hosts": {"Bad-Name": {}}}, "hosts.Bad-Name"),
    ({"project": "p", "relations": [{"from": "a", "to": "b", "kind": "calls", "verified": "code"}]}, "facts come from sources"),
    ({"project": "p", "relations": [{"from": "a", "to": "b", "kind": "calls", "verified": "attested"}]}, "needs a reason"),
    ({"project": "p", "hints": [{"match": "(", "to": "x"}]}, "bad regex"),
    ({"project": "p", "surprise": 1}, "unknown keys"),
])
def test_config_check_explains_mistakes(data, needle):
    assert any(needle in e for e in check(data))


def test_a_contradicted_kind_is_labelled_on_the_map():
    g = small_graph()
    g.add("lab.jobs.report", "job", "report", "t")
    g.rel("lab.jobs.report", "lab.db", "writes", "counts", "registry", verified="code", evidence="r.sh:3: SELECT",
          kind_proof="contradicted")
    finalize(g)
    text = emit_model(to_json(g))
    assert "'counts (kind contradicted)'" in text


def test_second_level_groups_get_their_own_focused_view():
    g = small_graph()
    g.add("lab.jobs.backup", "job", "backup", "t")
    g.add("lab.jobs.report", "job", "report", "t")
    finalize(g)
    views = emit_views(to_json(g))
    assert "view lab_jobs of lab.jobs" in views
    assert "view lab_api of lab.api" not in views


def test_scoped_views_name_each_outside_neighbour_so_it_is_not_collapsed():
    g = small_graph()
    g.add("lab.jobs.backup", "job", "backup", "t")
    g.add("lab.jobs.report", "job", "report", "t")
    g.add("cloud", "external", "Cloud", "t")
    g.add("cloud.bucket", "datastore", "Bucket", "t")
    g.rel("lab.jobs.backup", "cloud.bucket", "writes", "upload", "t")
    finalize(g)
    views = emit_views(to_json(g))
    jobs_view = views.split("view lab_jobs of lab.jobs")[1].split("\n  }")[0]
    assert "include cloud.bucket, lab.db" in jobs_view or "include cloud.bucket" in jobs_view
