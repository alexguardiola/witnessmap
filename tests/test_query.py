import time
from datetime import datetime, timedelta, timezone

from witnessmap import query

NOW = datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc)


def el(eid, kind="service", title=None, **extra):
    parent = eid.rsplit(".", 1)[0] if "." in eid else None
    return {"id": eid, "kind": kind, "title": title or eid.rsplit(".", 1)[-1].title(), "parent": parent,
            "description": "", "technology": "", "tags": [], "metadata": {}, "links": [], "source": "t", **extra}


def rel(src, dst, verified="config", kind="calls", **extra):
    return {"from": src, "to": dst, "kind": kind, "title": f"{src} to {dst}", "technology": "", "source": "t",
            "evidence": "compose.yaml:1", "verified": verified, "kind_proof": None, **extra}


def make(elements, relations, drift=(), **extra):
    return {"schema_version": 2, "generated": NOW.isoformat(), "sources": {"compose": {"ok": True, "count": 1}},
            "elements": list(elements), "relations": list(relations), "drift": list(drift), **extra}


def lab():
    elements = [el("lab", "group"), el("lab.web", title="Web shop"), el("lab.api", title="Notes API"),
                el("lab.api.worker", title="Worker"), el("lab.db", "database", "Postgres"), el("lab.cache"),
                el("lab.jobs", "job"), el("lab.report"), el("lab.cron", "job")]
    relations = [
        rel("lab.web", "lab.api"),
        rel("lab.api.worker", "lab.db", "code"),
        rel("lab.report", "lab.web", "declared"),
        rel("lab.api", "lab.cache", "observed", runtime={"count": 9, "last_seen": "2026-01-09T00:00:00Z",
                                                          "source": "jaeger"}),
        rel("lab.cache", "lab.api", "attested"),
        rel("lab.cron", "lab.report", "attested"),
        rel("lab.jobs", "lab.api.worker"),
    ]
    drift = [{"kind": "touches_candidate", "item": "lab.jobs -> lab.api.worker", "detail": "no config", "accepted": None},
             {"kind": "stale_node", "item": "lab.cache", "detail": "", "accepted": "known"},
             {"kind": "stale_node", "item": "lab.web", "detail": "", "accepted": None}]
    return make(elements, relations, drift)


def ids(entries):
    return [e["id"] for e in entries]


def test_overview_counts_everything_it_is_given():
    model = lab()
    model["coverage"] = {"relations": {"total": 7}}
    model["blind_spots"] = [{"kind": "x", "item": "y", "detail": ""}]
    model["sources"]["k8s"] = {"ok": False}
    out = query.overview(model)
    assert out["elements"]["service"] == 5 and out["elements"]["job"] == 2
    assert out["relations"] == {"config": 2, "code": 1, "declared": 1, "observed": 1, "attested": 2}
    assert out["open_drift"] == {"touches_candidate": 1, "stale_node": 1}
    assert out["coverage"] == {"relations": {"total": 7}}
    assert out["blind_spots"] == 1 and out["failed_sources"] == ["k8s"]
    assert out["generated"] == NOW.isoformat()


def test_overview_of_a_v1_model_has_no_coverage():
    model = lab()
    del model["generated"]
    out = query.overview(model)
    assert out["coverage"] is None and out["blind_spots"] == 0 and out["generated"] == ""


def test_search_ranks_id_and_title_matches_first():
    model = make([el("a.db", title="Cache"), el("a.cache", title="Store"), el("a.x", title="Y", description="a cache"),
                  el("a.y", technology="Redis cache"), el("a.z", tags=["cache_layer"])], [])
    found = query.search(model, "CACHE")
    assert ids(found)[0] == "a.cache" and ids(found)[1] == "a.db"
    assert set(ids(found)) == {"a.db", "a.cache", "a.x", "a.y", "a.z"}


def test_search_filters_by_kind_and_limit():
    model = lab()
    assert ids(query.search(model, "lab", kind="job")) == ["lab.cron", "lab.jobs"]
    assert len(query.search(model, "lab", limit=3)) == 3
    assert query.search(model, "nothing-here") == []


def test_element_lists_children_relations_of_descendants_and_drift():
    out = query.element(lab(), "lab.api")
    assert out["element"]["id"] == "lab.api" and out["children"] == ["lab.api.worker"]
    incoming = {(r["from"], r["verified"]): r for r in out["in"]}
    assert set(incoming) == {("lab.web", "config"), ("lab.cache", "attested"), ("lab.jobs", "config")}
    assert incoming[("lab.jobs", "config")]["via_descendant"] == "lab.api.worker"
    assert "via_descendant" not in incoming[("lab.web", "config")]
    outgoing = {r["to"]: r for r in out["out"]}
    assert outgoing["lab.db"]["via_descendant"] == "lab.api.worker"
    assert outgoing["lab.cache"]["runtime"]["count"] == 9
    assert {"kind", "title", "evidence", "kind_proof", "verified", "runtime"} <= set(outgoing["lab.cache"])
    assert out["drift"] == []
    worker = query.element(lab(), "lab.api.worker")
    assert [d["item"] for d in worker["drift"]] == ["lab.jobs -> lab.api.worker"]
    assert query.element(lab(), "lab.cache")["drift"][0]["accepted"] == "known"


def test_element_drift_matches_whole_ids_only():
    model = make([el("a.db"), el("a.dbx")], [], [{"kind": "k", "item": "a.dbx", "detail": "", "accepted": None}])
    assert query.element(model, "a.db")["drift"] == []
    assert len(query.element(model, "a.dbx")["drift"]) == 1


def test_unknown_element_gets_suggestions():
    out = query.element(lab(), "api")
    assert "error" in out and "lab.api" in out["did_you_mean"]
    assert "error" in query.impact(lab(), "nope") and "error" in query.path(lab(), "lab.web", "nope")


def test_impact_levels_paths_and_weakest_trust():
    out = query.impact(lab(), "lab.api")
    levels = {lv["level"]: {e["id"]: e for e in lv["affected"]} for lv in out["levels"]}
    assert set(levels[1]) == {"lab.web", "lab.cache", "lab.jobs"}
    assert levels[1]["lab.jobs"]["path"] == ["lab.jobs", "lab.api.worker"]
    assert set(levels[2]) == {"lab.report"} and set(levels[3]) == {"lab.cron"}
    assert levels[2]["lab.report"]["weakest"] == "declared"
    assert levels[3]["lab.cron"]["path"] == ["lab.cron", "lab.report", "lab.web", "lab.api"]
    assert levels[3]["lab.cron"]["weakest"] == "declared"
    assert levels[1]["lab.web"]["weakest"] == "config"
    assert out["affected_count"] == 5 and out["truncated"] is False


def test_impact_depth_limits_the_closure():
    out = query.impact(lab(), "lab.api", depth=1)
    assert [lv["level"] for lv in out["levels"]] == [1] and out["depth"] == 1


def test_impact_survives_cycles_and_never_lists_the_element_or_its_descendants():
    out = query.impact(lab(), "lab.api")
    seen = [e["id"] for lv in out["levels"] for e in lv["affected"]]
    assert "lab.api" not in seen and "lab.api.worker" not in seen and len(seen) == len(set(seen))


def test_impact_relies_on_lists_direct_dependencies():
    out = query.impact(lab(), "lab.api")
    assert {r["id"]: r["verified"] for r in out["relies_on"]} == {"lab.cache": "observed", "lab.db": "code"}


def test_impact_facts_only_ignores_attested_and_declared_edges():
    out = query.impact(lab(), "lab.api", facts_only=True)
    seen = {e["id"] for lv in out["levels"] for e in lv["affected"]}
    assert seen == {"lab.web", "lab.jobs"} and out["facts_only"] is True


def test_impact_depends_kind_is_included():
    model = make([el("a"), el("b")], [rel("a", "b", kind="depends")])
    assert ids(query.impact(model, "b")["levels"][0]["affected"]) == ["a"]


def test_impact_caps_depth_and_results():
    chain = make([el(f"n{i}") for i in range(10)], [rel(f"n{i + 1}", f"n{i}") for i in range(9)])
    assert len(query.impact(chain, "n0", depth=50)["levels"]) == 6
    star = make([el("hub")] + [el(f"s{i}") for i in range(300)], [rel(f"s{i}", "hub") for i in range(300)])
    out = query.impact(star, "hub")
    assert out["affected_count"] == 200 and out["truncated"] is True


def test_drift_hides_accepted_by_default():
    out = query.drift(lab())
    assert out["total"] == 2 and {d["kind"] for d in out["entries"]} == {"touches_candidate", "stale_node"}
    assert query.drift(lab(), include_accepted=True)["total"] == 3
    assert query.drift(lab(), kind="stale_node")["total"] == 1


def test_drift_is_bounded():
    many = [{"kind": "k", "item": f"i{n}", "detail": "", "accepted": None} for n in range(300)]
    out = query.drift(make([], [], many), limit=100)
    assert len(out["entries"]) == 100 and out["total"] == 300 and out["truncated"] is True


def test_coverage_of_a_v2_model_and_a_v1_model():
    model = lab()
    model["coverage"] = {"relations": {"total": 7, "facts": 4}}
    model["blind_spots"] = [{"kind": "k", "item": "i", "detail": "d"}]
    out = query.coverage(model)
    assert out["available"] is True and out["coverage"]["relations"]["facts"] == 4
    assert out["blind_spots"] == model["blind_spots"]
    old = query.coverage(lab())
    assert old["available"] is False and "regenerate" in old["reason"]


def test_path_finds_the_shortest_directed_chain_or_none():
    out = query.path(lab(), "lab.cron", "lab.api")
    assert out["found"] is True and out["elements"] == ["lab.cron", "lab.report", "lab.web", "lab.api"]
    assert [h["verified"] for h in out["hops"]] == ["attested", "declared", "config"]
    assert out["weakest"] == "declared"
    missing = query.path(lab(), "lab.db", "lab.web")
    assert missing["found"] is False and missing["hops"] == []
    assert query.path(lab(), "lab.cron", "lab.api", max_hops=2)["found"] is False


def test_path_follows_descendants_of_both_ends():
    out = query.path(lab(), "lab.jobs", "lab.db")
    assert out["found"] and out["elements"] == ["lab.jobs", "lab.api.worker", "lab.db"]
    assert query.path(lab(), "lab.jobs", "lab.api")["elements"] == ["lab.jobs", "lab.api.worker"]


def test_staleness():
    fresh = make([], [])
    assert query.staleness(fresh, now=NOW + timedelta(hours=47)) is None
    old = query.staleness(fresh, now=NOW + timedelta(hours=49))
    assert old["stale"] is True and old["age_hours"] == 49.0
    assert query.staleness(fresh, now=NOW + timedelta(hours=49), max_age_hours=100) is None
    bad = query.staleness({**fresh, "generated": "yesterday"}, now=NOW)
    assert bad["stale"] is True and "unparseable" in bad["reason"]
    assert query.staleness({k: v for k, v in fresh.items() if k != "generated"}, now=NOW)["stale"] is True


def test_a_5000_element_model_stays_fast():
    n = 5000
    model = make([el(f"h{i // 50}.s{i % 50}") for i in range(n)],
                 [rel(f"h{i // 50}.s{i % 50}", f"h{(i * 7 + 1) % 100}.s{(i * 3) % 50}") for i in range(n * 2)])
    start = time.perf_counter()
    query.impact(model, "h1.s1", depth=6)
    query.search(model, "s4")
    query.element(model, "h1")
    query.path(model, "h0.s0", "h99.s49")
    query.overview(model)
    assert time.perf_counter() - start < 2.0
