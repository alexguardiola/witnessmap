import json
import shutil
import time
from pathlib import Path

import pytest

from witnessmap.collectors.terraform import collect
from witnessmap.config import Config
from witnessmap.emit import default_spec, spec_kinds
from witnessmap.model import Graph, finalize, to_json, validate_model
from witnessmap.resolve import Resolver

FIXTURES = Path(__file__).parent / "fixtures" / "terraform"
KINDS = spec_kinds(default_spec())


def run(tmp_path, files=None, spec=None, fixtures=("state.json",)):
    for name in fixtures:
        shutil.copy(FIXTURES / name, tmp_path / name)
    for name, text in (files or {}).items():
        (tmp_path / name).write_text(text if isinstance(text, str) else json.dumps(text))
    cfg = Config(tmp_path / "witnessmap.yaml", {"project": "t", "terraform": spec or {"state": "*.json"}})
    g, resolver = Graph(), Resolver()
    count = collect(cfg, g, resolver)
    return g, resolver, count


@pytest.fixture
def state(tmp_path):
    return run(tmp_path)


def structural_errors(g):
    return [e for e in validate_model(to_json(g), *KINDS) if not e.startswith("coverage")]


def rels(g, **match):
    return [r for r in g.relations if all(r[k] == v for k, v in match.items())]


def test_modules_become_groups_under_the_root(state):
    els = state[0].elements
    assert els["infra"]["kind"] == "platform"
    assert els["infra.net"]["kind"] == "group" and els["infra.net"]["parent"] == "infra"
    assert els["infra.net.deep"]["kind"] == "group"
    assert "infra.net.deep.aws_sqs_queue_q" in els


def test_root_id_and_title_come_from_config(tmp_path):
    g, _, _ = run(tmp_path, spec={"state": "*.json", "id": "cloud", "title": "Prod cloud"})
    assert g.elements["cloud"]["title"] == "Prod cloud"
    assert "cloud.aws_db_instance_main" in g.elements and "infra" not in g.elements


def test_managed_resource_fields(state):
    el = state[0].elements["infra.aws_db_instance_main"]
    assert (el["kind"], el["title"], el["technology"]) == ("datastore", "aws_db_instance.main", "aws_db_instance")
    assert el["metadata"] == {"provider": "aws", "address": "aws_db_instance.main", "mode": "managed"}


def test_count_and_for_each_indexes(state):
    els = state[0].elements
    assert els["infra.aws_instance_web"]["title"] == "aws_instance.web[0]"
    assert els["infra.aws_instance_web_2"]["title"] == "aws_instance.web[1]"
    assert els["infra.net.aws_s3_bucket_logs"]["title"] == 'aws_s3_bucket.logs["audit"]'
    assert els["infra.net.aws_s3_bucket_logs"]["metadata"]["address"] == 'module.net.aws_s3_bucket.logs["audit"]'


def test_kinds_by_resource_type(state):
    els = state[0].elements
    assert els["infra.aws_lb_front"]["kind"] == "proxy"
    assert els["infra.aws_instance_web"]["kind"] == "service"
    assert els["infra.net.aws_s3_bucket_logs"]["kind"] == "datastore"
    assert els["infra.net.deep.aws_sqs_queue_q"]["kind"] == "datastore"
    assert els["infra.net.aws_subnet_a"]["kind"] == "service"


def test_data_resources_are_skipped_silently(state):
    g = state[0]
    assert not any("aws_ami" in e for e in g.elements)
    assert not any("aws_ami" in d["item"] + d["detail"] for d in g.drift)


def test_unknown_mode_is_drift(state):
    g = state[0]
    assert [(d["item"], d["detail"]) for d in g.drift if d["kind"] == "unknown_terraform_mode"] == [
        ("example_widget.odd", "mode 'ephemeral'")]
    assert not any("example_widget" in e for e in g.elements)


def test_depends_on_relations(state):
    g = state[0]
    r = rels(g, **{"from": "infra.aws_instance_web", "to": "infra.aws_db_instance_main"})
    assert len(r) == 1
    assert (r[0]["kind"], r[0]["title"], r[0]["verified"]) == ("depends", "depends_on", "config")
    assert r[0]["evidence"] == "state.json: aws_instance.web[0]"
    assert rels(g, **{"from": "infra.aws_instance_web_2", "to": "infra.aws_db_instance_main"})


def test_depends_on_fans_out_over_indexes_and_modules(state):
    g = state[0]
    for target in ("infra.aws_instance_web", "infra.aws_instance_web_2", "infra.net.aws_subnet_a"):
        assert rels(g, **{"from": "infra.aws_lb_front", "to": target})
    assert rels(g, **{"from": "infra.net.deep.aws_sqs_queue_q", "to": "infra.net.aws_subnet_a"})


def test_unresolved_dependency_is_drift_and_data_dependency_is_not(state):
    drift = [(d["item"], d["detail"]) for d in state[0].drift if d["kind"] == "unresolved_terraform_reference"]
    assert drift == [("infra.aws_instance_web", "aws_missing.nowhere")]


def test_hostnames_register_in_the_resolver(state):
    resolver = state[1]
    assert resolver.host("db.example.com:5432") == "infra.aws_db_instance_main"
    assert resolver.url("https://front.example.com/x")[0] == "infra.aws_lb_front"
    assert resolver.host("192.0.2.10") == "infra.aws_instance_web"
    assert resolver.host("192.0.2.11") == "infra.aws_instance_web_2"
    assert resolver.host("audit.s3.example.com") == "infra.net.aws_s3_bucket_logs"


def test_sensitive_hostnames_are_not_registered(state):
    assert state[1].host("198.51.100.7") is None


def test_no_values_reach_the_model(state):
    g = state[0]
    finalize(g)
    text = json.dumps(to_json(g))
    for secret in ("not-a-real-password", "Uid=app", "ami-not-real"):
        assert secret not in text
    assert "db.example.com" not in text


def test_count_is_elements_plus_relations(tmp_path):
    g, _, count = run(tmp_path)
    assert count == len(g.elements) + len(g.relations) == 10 + 6


def test_model_is_valid(state):
    g = state[0]
    finalize(g)
    assert structural_errors(g) == []


def test_plan_reads_planned_values_and_configuration_references(tmp_path):
    g, resolver, _ = run(tmp_path, fixtures=("plan.json",))
    assert {"infra.aws_db_instance_main", "infra.aws_instance_app", "infra.net.aws_subnet_a",
            "infra.net.aws_lb_gw"} <= set(g.elements)
    r = rels(g, **{"from": "infra.aws_instance_app", "to": "infra.aws_db_instance_main"})
    assert len(r) == 1
    assert (r[0]["kind"], r[0]["title"], r[0]["verified"]) == ("depends", "references", "config")
    assert r[0]["evidence"] == "plan.json: aws_instance.app"
    inner = rels(g, **{"from": "infra.net.aws_lb_gw", "to": "infra.net.aws_subnet_a"})
    assert len(inner) == 1 and inner[0]["evidence"] == "plan.json: module.net.aws_lb.gw"


def test_plan_ignores_variables_modules_and_data_and_flags_missing_resources(tmp_path):
    g, _, _ = run(tmp_path, fixtures=("plan.json",))
    assert len(g.relations) == 2
    assert [(d["item"], d["detail"]) for d in g.drift] == [
        ("infra.aws_instance_app", "aws_missing.thing")]
    assert g.drift[0]["kind"] == "unresolved_terraform_reference"


def test_glob_matching_nothing_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        run(tmp_path, spec={"state": "nothing-*.json"}, fixtures=())


def test_missing_state_option_raises(tmp_path):
    with pytest.raises(ValueError):
        run(tmp_path, spec={"id": "infra"}, fixtures=())


@pytest.mark.parametrize("text", ["{}", "[]", '{"format_version": "1.0"}', "null", '{"values": ', "not json",
                                  '{"values": []}'])
def test_bad_files_raise(tmp_path, text):
    with pytest.raises(ValueError):
        run(tmp_path, files={"bad.json": text}, fixtures=())


def test_null_and_malformed_parts_become_notes(tmp_path):
    doc = {"values": {"root_module": {"resources": [None, 5, {"mode": "managed"},
                                                    {"address": "a_b.c", "mode": "managed", "type": "a_b", "name": "c",
                                                     "provider_name": None, "values": None, "sensitive_values": None,
                                                     "depends_on": None}],
                                      "child_modules": [None, {"address": "module.m", "resources": None,
                                                               "child_modules": None}]}}}
    g, _, _ = run(tmp_path, files={"x.json": doc}, fixtures=())
    assert "infra.a_b_c" in g.elements and "infra.m" in g.elements
    assert len([d for d in g.drift if d["kind"] == "malformed_terraform_entry"]) == 3


def test_null_root_module_gives_just_the_root(tmp_path):
    g, _, count = run(tmp_path, files={"x.json": {"values": {"root_module": None}}}, fixtures=())
    assert list(g.elements) == ["infra"] and count == 1


def test_many_resources_are_fast(tmp_path):
    resources = [{"address": f"aws_instance.n{i}", "mode": "managed", "type": "aws_instance", "name": f"n{i}",
                  "values": {"private_ip": f"10.0.{i // 250}.{i % 250}"},
                  "depends_on": [f"aws_instance.n{i - 1}"] if i else []} for i in range(3000)]
    start = time.monotonic()
    g, _, _ = run(tmp_path, files={"x.json": {"values": {"root_module": {"resources": resources}}}}, fixtures=())
    assert len(g.elements) == 3001 and len(g.relations) == 2999
    assert time.monotonic() - start < 10


def test_deep_module_nesting(tmp_path):
    node: dict = {"address": "module.m", "resources": []}
    root = node
    for i in range(50):
        node["resources"] = [{"address": f"r{i}", "mode": "managed", "type": "a_b", "name": f"r{i}"}]
        child = {"address": f"{node['address']}.module.m", "resources": []}
        node["child_modules"] = [child]
        node = child
    g, _, _ = run(tmp_path, files={"x.json": {"values": {"root_module": {"child_modules": [root]}}}}, fixtures=())
    assert len(g.elements) == 102
    assert "infra.m.a_b_r0" in g.elements


def test_keyword_names_stay_valid(tmp_path):
    doc = {"values": {"root_module": {"resources": [
        {"address": "x.model", "mode": "managed", "type": "model", "name": "view"}]}}}
    g, _, _ = run(tmp_path, files={"x.json": doc}, fixtures=())
    finalize(g)
    assert structural_errors(g) == []
