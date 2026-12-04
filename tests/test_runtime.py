"""Runtime evidence, coverage, blind spots and health, through `witnessmap generate` and model.json."""
import json

import pytest
import yaml

from witnessmap.cli import EXIT_OK, EXIT_REJECTED, EXIT_USAGE, main
from witnessmap.runtime import parse_edges, parse_hubble, parse_jaeger, parse_prometheus

COMPOSE = {"services": {
    "api": {"image": "ghcr.io/example/api:1", "environment": {"SEARCH_URL": "http://search:7700", "QUEUE_URL": "http://queue:5672"}},
    "search": {"image": "ghcr.io/example/search:1"},
    "queue": {"image": "ghcr.io/example/queue:1"},
    "db": {"image": "postgres:16"},
    "web": {"image": "ghcr.io/example/web:1"},
}}
BASE = {
    "project": "acorn",
    "hosts": {"lab": {"compose": "docker-compose.yml"}},
    "externals": {"mail": {"title": "Mail", "domains": ["smtp.example.org"]}},
    "relations": [
        {"from": "lab.web", "to": "lab.api", "kind": "calls", "title": "pages", "verified": "attested", "reason": "I wrote it"},
        {"from": "lab.api", "to": "mail", "kind": "notifies", "title": "receipts"},
    ],
    "invariants": {"sources_nonempty": False},
}


def jaeger(*rows):
    return json.dumps({"data": [{"parent": a, "child": b, "callCount": n} for a, b, n in rows]})


def generate(tmp_path, runtime=None, files=None, **extra):
    cfg = {**BASE, **extra}
    if runtime is not None:
        cfg["runtime"] = runtime
    (tmp_path / "witnessmap.yaml").write_text(yaml.safe_dump(cfg))
    (tmp_path / "docker-compose.yml").write_text(yaml.safe_dump(COMPOSE))
    for name, text in (files or {}).items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    code = main(["generate", "-c", str(tmp_path / "witnessmap.yaml"), "-o", str(tmp_path / "out")])
    path = tmp_path / "out" / "model.json"
    return code, json.loads(path.read_text()) if path.exists() else None


def rel(model, src, dst):
    hits = [r for r in model["relations"] if (r["from"], r["to"]) == (src, dst)]
    assert len(hits) == 1, hits
    return hits[0]


def drift(model, kind):
    return [d["item"] for d in model["drift"] if d["kind"] == kind]


def spots(model, kind):
    return [b["item"] for b in model["blind_spots"] if b["kind"] == kind]


def test_without_runtime_the_model_says_it_is_not_measured(tmp_path, capsys):
    code, model = generate(tmp_path)
    assert code == EXIT_OK
    assert model["schema_version"] == 2 and model["coverage"]["runtime"] is None
    assert spots(model, "no_runtime_evidence") == ["acorn"]
    assert all(r["runtime"] is None for r in model["relations"])
    assert "runtime: not measured" in capsys.readouterr().out
    assert main(["coverage", "-o", str(tmp_path / "out"), "--outputs"]) == EXIT_OK
    assert "explained_pct=\n" in capsys.readouterr().out


def test_runtime_confirms_claims_adds_unmodeled_traffic_and_reports_silence(tmp_path, capsys):
    files = {"rt/deps.json": jaeger(("web", "api", 120), ("api", "search", 40), ("api", "db", 900),
                                    ("api", "smtp.example.org", 3), ("api", "ghost-svc", 5), ("user", "web", 50))}
    code, model = generate(tmp_path, {"jaeger": "rt/deps.json", "ignore": ["user"], "window": "7d"}, files)
    assert code == EXIT_OK

    promoted = rel(model, "lab.web", "lab.api")
    assert (promoted["verified"], promoted["evidence"]) == ("observed", "runtime: 120 calls seen by jaeger")
    assert promoted["runtime"] == {"count": 120, "last_seen": "", "source": "jaeger"}
    assert rel(model, "lab.api", "mail")["verified"] == "observed"          # external resolved by its domain

    confirmed = rel(model, "lab.api", "lab.search")
    assert (confirmed["verified"], confirmed["runtime"]["count"]) == ("config", 40)   # a fact stays what it was

    added = rel(model, "lab.api", "lab.db")
    assert (added["kind"], added["title"], added["verified"], added["source"]) == ("calls", "observed traffic", "observed", "runtime:jaeger")
    assert drift(model, "observed_unmodeled") == ["lab.api -> lab.db"]
    assert drift(model, "observed_unresolved") == ["ghost-svc"]
    assert drift(model, "relation_silent") == ["lab.api -> lab.queue"]       # api is instrumented, the call never happened

    assert model["coverage"]["runtime"] == {
        "sources": ["jaeger"], "edges": 5, "explained": 3, "unexplained": 1, "unresolved": 1, "explained_pct": 75.0,
        "checkable": 4, "silent": 1}
    assert model["coverage"]["relations"]["observed"] == 3 and model["coverage"]["relations"]["declared"] == 0
    assert spots(model, "not_seen_at_runtime") == ["lab.queue"]
    assert spots(model, "runtime_names_unresolved") == ["acorn"]
    out = capsys.readouterr().out
    assert "runtime: the map explains 3 of 4 observed edges (75%); 1 unresolved; 1 of 4 checkable relations silent" in out


def test_a_relation_whose_caller_is_not_instrumented_is_never_called_silent(tmp_path):
    files = {"rt/deps.json": jaeger(("web", "api", 1))}
    _, model = generate(tmp_path, {"jaeger": "rt/deps.json"}, files)
    assert drift(model, "relation_silent") == []          # api never appears as a caller: nothing can be said
    assert model["coverage"]["runtime"]["checkable"] == 1


def test_silent_can_be_turned_off_and_names_map_runtime_names(tmp_path):
    files = {"rt/deps.json": jaeger(("frontend-v2", "api", 7), ("api", "search", 1))}
    _, model = generate(tmp_path, {"jaeger": "rt/deps.json", "names": {"frontend-v2": "lab.web"}, "silent": False}, files)
    assert rel(model, "lab.web", "lab.api")["verified"] == "observed"
    assert drift(model, "relation_silent") == [] and model["coverage"]["runtime"]["checkable"] == 0


@pytest.mark.parametrize("text", ["", "{", "[1, 2]", '{"data": 5}', "\x00\x01 binary"])
def test_a_broken_export_fails_its_source_and_rejects_the_model(tmp_path, text, capsys):
    code, model = generate(tmp_path, {"jaeger": "rt/deps.json"}, {"rt/deps.json": text}, invariants={})
    assert code == EXIT_REJECTED and model is None
    assert "source runtime:jaeger" in capsys.readouterr().err


def test_a_broken_export_allowed_by_the_invariants_is_a_blind_spot_not_a_crash(tmp_path):
    code, model = generate(tmp_path, {"jaeger": "rt/missing.json"})
    assert code == 2 and model["sources"]["runtime:jaeger"]["ok"] is False
    assert "runtime:jaeger" in spots(model, "source_failed")
    assert str(tmp_path) not in json.dumps(model)


def test_hostile_runtime_names_never_reach_the_model_raw(tmp_path):
    evil = "x' onerror=alert(1) \n<script>"
    files = {"rt/deps.json": jaeger((evil, "api", 2), ("a" * 5000, "api", 1))}
    _, model = generate(tmp_path, {"jaeger": "rt/deps.json"}, files)
    text = json.dumps(model)
    assert "<script>" not in text and "onerror" not in text and "a" * 300 not in text
    assert "(unprintable name)" in drift(model, "observed_unresolved")


def test_unknown_runtime_keys_and_bad_names_are_config_errors(tmp_path, capsys):
    code, _ = generate(tmp_path, {"jeager": "x.json"})
    assert code == EXIT_USAGE and "runtime: unknown keys: jeager" in capsys.readouterr().err
    code, _ = generate(tmp_path, {"names": {"a": "Not An Id"}})
    assert code == EXIT_USAGE


def test_coverage_invariants_reject_a_map_that_explains_too_little(tmp_path, capsys):
    files = {"rt/deps.json": jaeger(("web", "db", 1), ("web", "search", 1), ("web", "api", 1))}
    code, model = generate(tmp_path, {"jaeger": "rt/deps.json"}, files,
                           invariants={"sources_nonempty": False, "min_explained_pct": 50, "max_blind_spots": 0, "min_fact_pct": 100})
    err = capsys.readouterr().err
    assert code == EXIT_REJECTED and model is None
    assert "min_explained_pct: 33.3% of the observed traffic is explained, need at least 50%" in err
    assert "max_blind_spots:" in err and "min_fact_pct:" in err


def test_min_explained_pct_without_runtime_is_not_measurable(tmp_path, capsys):
    code, _ = generate(tmp_path, invariants={"sources_nonempty": False, "min_explained_pct": 50})
    assert code == EXIT_REJECTED and "min_explained_pct: not measurable in this run" in capsys.readouterr().err


def test_coverage_command_prints_numbers_and_blind_spots(tmp_path, capsys):
    generate(tmp_path, {"jaeger": "rt/deps.json"}, {"rt/deps.json": jaeger(("web", "api", 2))})
    capsys.readouterr()
    assert main(["coverage", "-o", str(tmp_path / "out")]) == EXIT_OK
    out = capsys.readouterr().out
    assert "facts: 3 of 4 relations (75%)" in out and "health: not measured" in out and "not_seen_at_runtime  lab.db" in out
    assert main(["coverage", "-o", str(tmp_path / "out"), "--json"]) == EXIT_OK
    assert set(json.loads(capsys.readouterr().out)) == {"coverage", "blind_spots"}
    assert main(["coverage", "-o", str(tmp_path / "out"), "--outputs"]) == EXIT_OK
    assert capsys.readouterr().out.splitlines()[:3] == ["drift=0", "fact_pct=75", "explained_pct=100"]


def test_blind_spots_name_services_nobody_reports_on_and_unread_proxies(tmp_path):
    _, model = generate(tmp_path, hosts={"lab": {"compose": "docker-compose.yml"}},
                        elements={"lab.edge": {"kind": "proxy", "title": "Edge"}})
    assert spots(model, "calls_unknown") == ["lab.queue", "lab.search", "lab.web"]   # api has config facts, web only a claim
    assert spots(model, "proxy_routes_unread") == ["lab.edge"]


# ---- parsers ----

def test_parse_jaeger_accepts_both_shapes_and_skips_junk():
    rows = [{"parent": "a", "child": "b", "callCount": 2}, {"parent": "a"}, 7, {"parent": "a", "child": "c", "callCount": 0}]
    assert [(e.src, e.dst, e.count) for e in parse_jaeger(json.dumps(rows), "jaeger")] == [(["a"], ["b"], 2)]
    assert len(parse_jaeger(json.dumps({"data": rows}), "jaeger")) == 1


def test_parse_prometheus_vector_and_matrix_with_custom_labels():
    doc = {"status": "success", "data": {"resultType": "vector", "result": [
        {"metric": {"client": "web", "server": "api", "connection_type": ""}, "value": [1764806400, "12.5"]},
        {"metric": {"client": "web", "server": "idle"}, "value": [1764806400, "0"]},
        {"metric": {"client": "web"}, "value": [1764806400, "4"]},
        {"metric": {"client": "api", "server": "db"}, "values": [[1764800000, "0"], [1764806400, "NaN"], [1764803000, "3"]]},
    ]}}
    edges = parse_prometheus(json.dumps(doc), "prometheus", ("client", "server"))
    assert [(e.src[0], e.dst[0], e.count, e.last_seen) for e in edges] == [
        ("web", "api", 12, "2025-12-04T00:00:00+00:00"), ("api", "db", 3, "2025-12-03T23:03:20+00:00")]
    other = {"data": {"result": [{"metric": {"source_app": "a", "destination_app": "b"}, "value": [1, "1"]}]}}
    assert len(parse_prometheus(json.dumps(other), "prometheus", ("source_app", "destination_app"))) == 1
    with pytest.raises(ValueError):
        parse_prometheus("{}", "prometheus", ("client", "server"))


def test_parse_hubble_counts_forwarded_requests_only():
    def flow(src, dst, verdict="FORWARDED", reply=False, names=(), time="2026-12-01T10:00:00.123456789Z"):
        return json.dumps({"flow": {"time": time, "verdict": verdict, "is_reply": reply,
                                    "source": {"namespace": "shop", "pod_name": f"{src}-7d4f8b9c-xk2lp", "workloads": [{"name": src, "kind": "Deployment"}]},
                                    "destination": dst and {"namespace": "shop", "workloads": [{"name": dst}]} or {},
                                    "destination_names": list(names), "IP": {"source": "10.0.0.1", "destination": "192.0.2.9"}}})
    text = "\n".join([flow("web", "api"), flow("web", "api", time="2026-12-02T09:00:00Z"), flow("api", "web", reply=True),
                      flow("web", "db", verdict="DROPPED"), flow("api", "", names=["smtp.example.org"]), flow("api", ""),
                      "not json", "", "{}"])
    edges = {(tuple(e.src), tuple(e.dst)): e for e in parse_hubble(text, "hubble")}
    assert set(edges) == {(("web.shop", "web"), ("api.shop", "api")), (("api.shop", "api"), ("smtp.example.org",)),
                          (("api.shop", "api"), ("192.0.2.9",))}
    seen = edges[(("web.shop", "web"), ("api.shop", "api"))]
    assert (seen.count, seen.last_seen) == (2, "2026-12-02T09:00:00")
    with pytest.raises(ValueError):
        parse_hubble("just text\nmore text", "hubble")


def test_parse_edges_json_and_csv():
    as_json = json.dumps([{"from": "a", "to": "b", "count": 3, "last_seen": "2026-12-01"}, {"from": "a", "to": "c"}])
    assert [(e.src[0], e.dst[0], e.count, e.last_seen) for e in parse_edges(as_json, "edges")] == [
        ("a", "b", 3, "2026-12-01"), ("a", "c", 1, "")]
    assert [(e.src[0], e.dst[0], e.count) for e in parse_edges("from,to,count\na,b,9\n,b,1\n", "edges")] == [("a", "b", 9)]


def test_two_exports_add_up_and_a_large_export_stays_fast(tmp_path):
    big = json.dumps([{"from": f"svc-{i}", "to": "api", "count": 1} for i in range(20000)] + [{"from": "web", "to": "api", "count": 5}])
    files = {"rt/deps.json": jaeger(("web", "api", 10)), "rt/edges.json": big}
    code, model = generate(tmp_path, {"jaeger": "rt/deps.json", "edges": "rt/edges.json", "ignore": ["svc-*"]}, files)
    assert code == EXIT_OK and rel(model, "lab.web", "lab.api")["runtime"]["count"] == 15
    assert model["coverage"]["runtime"]["sources"] == ["edges", "jaeger"]


def test_a_call_inside_one_instrumented_element_is_not_checkable(tmp_path):
    files = {"rt/deps.json": jaeger(("api", "search", 1), ("api", "queue", 1), ("api", "smtp.example.org", 1))}
    _, model = generate(tmp_path, {"jaeger": "rt/deps.json"}, files,
                        elements={"lab.api.worker": {"kind": "service", "title": "Worker"}, "lab.api.cron": {"kind": "service", "title": "Cron"}},
                        relations=[{"from": "lab.api.worker", "to": "lab.api.cron", "kind": "calls"},
                                   {"from": "lab.api.worker", "to": "lab.db", "kind": "reads"}])
    assert drift(model, "relation_silent") == ["lab.api.worker -> lab.db"]


def test_a_coarse_edge_explains_children_without_proving_them(tmp_path):
    files = {"rt/deps.json": jaeger(("api", "search", 10))}
    _, model = generate(tmp_path, {"jaeger": "rt/deps.json"}, files,
                        elements={"lab.api.w1": {"kind": "service", "title": "W1"}, "lab.api.w2": {"kind": "service", "title": "W2"}},
                        relations=[{"from": "lab.api.w1", "to": "lab.search", "kind": "calls", "verified": "attested", "reason": "said so"},
                                   {"from": "lab.api.w2", "to": "lab.search", "kind": "calls"}])
    assert (rel(model, "lab.api.w1", "lab.search")["verified"], rel(model, "lab.api.w1", "lab.search")["runtime"]) == ("attested", None)
    assert (rel(model, "lab.api.w2", "lab.search")["verified"], rel(model, "lab.api.w2", "lab.search")["runtime"]) == ("declared", None)
    assert rel(model, "lab.api", "lab.search")["runtime"]["count"] == 10          # the relation at the level that was seen
    assert not {"lab.api.w1 -> lab.search", "lab.api.w2 -> lab.search"} & set(drift(model, "relation_silent"))
    assert model["coverage"]["runtime"]["explained"] == 1 and model["coverage"]["relations"]["observed"] == 0


def test_an_edge_seen_below_the_relation_does_prove_it(tmp_path):
    files = {"rt/edges.json": json.dumps([{"from": "lab.api.w1", "to": "lab.db", "count": 4}])}
    _, model = generate(tmp_path, {"edges": "rt/edges.json"}, files,
                        elements={"lab.api.w1": {"kind": "service", "title": "W1"}},
                        relations=[{"from": "lab.api", "to": "lab.db", "kind": "reads"}])
    assert rel(model, "lab.api", "lab.db")["verified"] == "observed"


def test_min_fact_pct_uses_the_exact_share_not_the_rounded_one(tmp_path, capsys):
    relations = [{"from": "lab.web", "to": f"lab.{t}", "kind": "calls"} for t in ("api", "db")]
    extra = {"services": {**COMPOSE["services"], "api": {"image": "x", "environment": {f"U{i}": f"http://{t}:1" for i, t in enumerate(
        ["search", "queue", "db", "web"])}}, "web": {"image": "x", "environment": {f"U{i}": f"http://{t}:1" for i, t in enumerate(
            ["search", "queue"] )}}, "queue": {"image": "x", "environment": {f"U{i}": f"http://{t}:1" for i, t in enumerate(
                ["search", "db", "web", "api"])}}, "search": {"image": "x", "environment": {"U0": "http://db:1", "U1": "http://api:1", "U2": "http://web:1"}}}}
    cfg = {**BASE, "relations": relations, "invariants": {"sources_nonempty": False, "min_fact_pct": 86.7}}
    (tmp_path / "witnessmap.yaml").write_text(yaml.safe_dump(cfg))
    (tmp_path / "docker-compose.yml").write_text(yaml.safe_dump(extra))
    code = main(["generate", "-c", str(tmp_path / "witnessmap.yaml"), "-o", str(tmp_path / "out")])
    assert code == EXIT_REJECTED and "min_fact_pct: 86.7% of the relations are facts, need at least 86.7%" in capsys.readouterr().err


def test_coverage_on_an_older_model_says_to_regenerate(tmp_path, capsys):
    (tmp_path / "model.json").write_text(json.dumps({"schema_version": 1, "elements": [], "relations": [], "drift": []}))
    for flag in ([], ["--json"], ["--outputs"]):
        assert main(["coverage", "-o", str(tmp_path), *flag]) == EXIT_USAGE
    assert "older Witnessmap" in capsys.readouterr().err
