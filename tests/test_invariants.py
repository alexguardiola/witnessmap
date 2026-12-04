from witnessmap.invariants import check_invariants


def model(jobs=2, relations=3, sources=None, ids=("lab", "lab.api")):
    elements = [{"id": i, "kind": "service"} for i in ids]
    elements += [{"id": f"lab.jobs.j{n}", "kind": "job"} for n in range(jobs)]
    rels = [{"from": "lab.jobs.j0", "to": "lab.api", "kind": "calls"} for _ in range(relations)]
    return {"elements": elements, "relations": rels,
            "sources": sources if sources is not None else {"compose": {"ok": True, "count": 4}}}


def test_a_healthy_model_passes_with_no_rules():
    assert check_invariants(model(), {}, None) == []
    assert check_invariants(model(), None, None) == []


def test_min_counts_by_kind_elements_and_relations():
    rules = {"min_counts": {"job": 3, "elements": 100, "relations": 3, "service": 2, "agent": 1}}
    assert check_invariants(model(), rules, None) == [
        "min_counts.job: found 2, need at least 3",
        "min_counts.elements: found 4, need at least 100",
        "min_counts.agent: found 0, need at least 1",
    ]


def test_must_have_relation_and_element():
    rules = {"must_have": [{"from": "lab.jobs.j0", "to": "lab.api"}, {"from": "lab.jobs.j1", "to": "lab.api"},
                           {"element": "lab"}, {"element": "ghost"}]}
    assert check_invariants(model(), rules, None) == [
        "must_have: relation lab.jobs.j1 -> lab.api is missing", "must_have: element ghost is missing"]


def test_sources_must_be_ok_and_non_empty_by_default():
    sources = {"compose": {"ok": True, "count": 4}, "cron": {"ok": False, "count": 2, "error": "password=not-a-real-value"},
               "n8n": {"ok": True, "count": 0}}
    out = check_invariants(model(sources=sources), {}, None)
    assert out == ["source cron failed", "source n8n found nothing"]
    assert "not-a-real-value" not in " ".join(out)


def test_sources_nonempty_can_be_turned_off():
    sources = {"n8n": {"ok": False, "count": 0}}
    assert check_invariants(model(sources=sources), {"sources_nonempty": False}, None) == []


def test_max_drop_pct_defaults_to_thirty():
    previous = model(jobs=10, relations=10)
    now = model(jobs=2, relations=9)
    out = check_invariants(now, {}, previous)
    assert out == ["elements dropped 67% (12 -> 4), more than the 30% allowed"]


def test_max_drop_pct_is_configurable_and_exact_limit_passes():
    previous = model(jobs=8, relations=10)
    now = model(jobs=5, relations=7)
    assert check_invariants(now, {"max_drop_pct": 30}, previous) == []
    assert check_invariants(now, {"max_drop_pct": 20}, previous) == [
        "elements dropped 30% (10 -> 7), more than the 20% allowed",
        "relations dropped 30% (10 -> 7), more than the 20% allowed"]


def test_no_previous_model_skips_the_drop_check():
    assert check_invariants(model(jobs=0, relations=0), {"max_drop_pct": 0}, None) == []
