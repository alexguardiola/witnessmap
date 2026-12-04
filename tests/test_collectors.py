import json
import shutil
from pathlib import Path

import pytest

from witnessmap.collectors import collect_all
from witnessmap.collectors.jobs import job_name
from witnessmap.config import load
from witnessmap.emit import default_spec, spec_kinds
from witnessmap.model import finalize, to_json, validate_model

FIXTURES = Path(__file__).parent / "fixtures" / "collectors"
KINDS = spec_kinds(default_spec())
PERSON_STRINGS = ["FICTION-owner-id-0001", "Fictional Person Alpha", "Fictional Person Beta", "Fictional Person Gamma",
                  "alpha.person@example.invalid", "beta.person@example.invalid"]


def build(tmp_path, edit=None, files=None):
    """Copy the fixture tree, apply an edit to the config dict and extra files, and collect everything."""
    root = tmp_path / "proj"
    shutil.copytree(FIXTURES, root)
    for name, text in (files or {}).items():
        (root / name).write_text(text)
    cfg = load(root / "witnessmap.yaml")
    if edit:
        edit(cfg.data)
    return collect_all(cfg), cfg


@pytest.fixture
def got(tmp_path):
    return build(tmp_path)[0]


def els(c):
    return c.graph.elements


def rels(c, **match):
    return [r for r in c.graph.relations if all(r[k] == v for k, v in match.items())]


def drift(c, kind):
    return [(d["item"], d["detail"]) for d in c.graph.drift if d["kind"] == kind]


def test_whole_fixture_makes_a_valid_model(got):
    finalize(got.graph)
    assert validate_model(to_json(got.graph), *KINDS) == []
    assert all(s["ok"] for s in got.graph.sources.values())


def test_sources_are_recorded_with_counts(got):
    s = got.graph.sources
    assert s["config"] == {"ok": True, "count": 7}
    assert (s["compose:lab"]["count"], s["compose:gpu"]["count"]) == (6, 3)
    assert (s["cron:lab"]["count"], s["systemd:lab"]["count"]) == (5, 3)
    assert (s["n8n"]["count"], s["powerplatform"]["count"]) == (3, 5)


def test_annotations_fill_hosts_externals_people_elements_and_relations(got):
    assert els(got)["lab"]["kind"] == "host" and els(got)["lab"]["title"] == "Lab server"
    assert els(got)["telegram"]["kind"] == "external" and els(got)["telegram"]["description"] == "Chat service"
    assert els(got)["owner"]["kind"] == "person"
    legacy = els(got)["lab.legacy"]
    assert (legacy["kind"], legacy["tags"], legacy["technology"], legacy["source"]) == ("service", ["stopped"], "bash", "config")
    assert got.resolver.host("api.telegram.org") == "telegram"
    attested = rels(got, **{"from": "owner", "to": "lab.api"})[0]
    assert (attested["verified"], attested["evidence"], attested["title"]) == ("attested", "attested: I use it daily", "browser")
    declared = rels(got, **{"from": "owner", "to": "lab.proxy"})[0]
    assert (declared["verified"], declared["evidence"]) == ("declared", "")


def test_compose_kind_follows_the_image(got):
    kinds = {k: els(got)[k]["kind"] for k in ("lab.db", "lab.cache", "lab.proxy", "lab.n8n", "lab.api", "lab.worker",
                                              "gpu.ollama", "gpu.gateway", "gpu.exporter")}
    assert kinds == {"lab.db": "datastore", "lab.cache": "datastore", "lab.proxy": "proxy", "lab.n8n": "platform",
                     "lab.api": "service", "lab.worker": "service", "gpu.ollama": "llmgateway",
                     "gpu.gateway": "llmgateway", "gpu.exporter": "service"}
    assert els(got)["gpu.ollama"]["tags"] == ["llm"] and els(got)["lab.api"]["tags"] == []


def test_compose_technology_drops_the_digest_and_ports_go_to_metadata(got):
    assert els(got)["lab.db"]["technology"] == "docker.io/library/postgres:16"
    assert els(got)["lab.worker"]["technology"] == "build"
    assert els(got)["lab.db"]["metadata"]["ports"] == "127.0.0.1:5432:5432"
    assert els(got)["lab.proxy"]["metadata"]["ports"] == "80:80, 443:443"
    assert els(got)["lab.worker"]["metadata"]["profiles"] == "jobs"
    assert els(got)["lab.db"]["source"] == "compose:lab"


def test_two_passes_resolve_a_service_declared_on_a_later_host(got):
    assert got.resolver.container("acorn-api") == "lab.api"
    assert got.resolver.host("api-internal") == "lab.api"
    model_call = rels(got, **{"from": "lab.api", "to": "gpu.ollama"})
    assert [(r["kind"], r["title"], r["verified"]) for r in model_call] == [("calls", "MODEL_URL", "config")]


def test_depends_on_list_and_dict_forms(got):
    deps = {(r["from"], r["to"]) for r in rels(got, kind="depends")}
    assert deps == {("lab.api", "lab.db"), ("lab.api", "lab.cache"), ("lab.worker", "lab.api"), ("lab.worker", "lab.db")}
    assert drift(got, "unresolved_depends_on") == [("lab.worker", "missing")]


def test_env_url_to_a_webhook_resolves_to_that_workflow_and_keeps_the_path_out(tmp_path):
    c, _ = build(tmp_path)
    notify = rels(c, **{"from": "lab.api", "to": "lab.n8n.helper"})
    assert [(r["kind"], r["title"]) for r in notify] == [("calls", "NOTIFY_URL")]
    assert c.webhooks == {"helper-hook-xyz": "lab.n8n.helper"}
    finalize(c.graph)
    assert "helper-hook-xyz" not in json.dumps(to_json(c.graph))
    assert not rels(c, **{"from": "lab.api", "to": "lab.n8n"})


def test_unresolved_env_url_is_drift_with_host_and_port_only(tmp_path):
    c, _ = build(tmp_path)
    assert sorted(drift(c, "unresolved_env_url")) == [("lab.api.BROKEN_URL", "nowhere.example:9000"),
                                                      ("lab.n8n.daily_summary.env_only", "OLLAMA_BASE")]
    assert "token-path" not in json.dumps(to_json(c.graph))


def test_env_forms_and_self_urls(got):
    assert [r["title"] for r in rels(got, **{"from": "lab.worker", "to": "lab.api", "kind": "calls"})] == ["API_URL"]
    assert not [r for r in got.graph.relations if r["from"] == "lab.worker" and r["title"] == "SELF_URL"]
    assert not any("SELF_URL" in item or "NO_EQUALS" in item for item, _ in drift(got, "unresolved_env_url"))


def test_endpoints_table_is_used_for_env_urls(tmp_path):
    def edit(data):
        data["endpoints"] = {"nowhere.example:9000": "gpu.ollama"}
    c, _ = build(tmp_path, edit)
    assert [r["title"] for r in rels(c, **{"from": "lab.api", "to": "gpu.ollama"})] == ["MODEL_URL", "BROKEN_URL"]


def test_crontab_jobs_skip_comments_blanks_and_assignments(got):
    jobs = {j.id: j for j in got.jobs if j.trigger == "cron"}
    assert sorted(jobs) == ["lab.jobs.backup", "lab.jobs.curl", "lab.jobs.healthcheck", "lab.jobs.ping",
                            "lab.jobs.startup_notify"]
    backup = jobs["lab.jobs.backup"]
    assert backup.schedule == "0 2 * * *"
    assert backup.commands == ["cd /opt/lab && /opt/lab/scripts/backup.sh --full >> /var/log/b.log 2>&1"]
    assert jobs["lab.jobs.startup_notify"].schedule == "@reboot"
    assert jobs["lab.jobs.ping"].schedule == "*/5 * * * *"
    assert drift(got, "unparsed_cron_line") == [("cron:lab:10", "not a cron entry")]


def test_job_element_carries_config_and_a_job_record_for_the_verifier(got, tmp_path):
    el = els(got)["lab.jobs.backup"]
    assert (el["kind"], el["technology"], el["description"], el["source"]) == ("job", "cron", "Nightly dump", "cron:lab")
    assert el["tags"] == ["area_data_ops"]
    assert el["metadata"] == {"trigger": "cron", "schedule": "0 2 * * *"}
    job = next(j for j in got.jobs if j.id == "lab.jobs.backup")
    code = str((tmp_path / "proj" / "lab" / "code").resolve())
    assert (job.host, job.name, job.enabled, job.code_root, job.path_map) == ("lab", "backup", True, code, {"/opt/lab": code})


def test_code_root_defaults_to_the_config_directory(tmp_path):
    def edit(data):
        del data["hosts"]["lab"]["code_root"], data["hosts"]["lab"]["path_map"]
    c, cfg = build(tmp_path, edit)
    job = next(j for j in c.jobs if j.id == "lab.jobs.backup")
    assert (job.code_root, job.path_map) == (str(cfg.root.resolve()), {})


@pytest.mark.parametrize("command,name", [
    ("cd /opt/x && /opt/x/bin/Daily-Report.sh --full", "Daily-Report"),
    ("/usr/bin/python3 /opt/x/ping.py", "ping"),
    ("cd /srv/a && cd b && python3 -m tools.healthcheck --quiet", "healthcheck"),
    ("python -m monitor", "monitor"),
    ("python3 -m tools.sync /opt/x/run.sh", "run"),
    ("FOO=1 /usr/bin/curl -fsS http://localhost/", "curl"),
    ("/usr/local/bin/startup-notify", "startup-notify"),
])
def test_job_name_rules(command, name):
    assert job_name(command) == name


def test_systemd_timer_finds_its_service_and_cleans_exec_prefixes(got):
    jobs = {j.id: j for j in got.jobs if j.trigger == "timer"}
    sync, tick = jobs["lab.jobs.sync"], jobs["lab.jobs.tick"]
    assert sync.schedule == "*-*-* 03:00"
    assert sync.commands == ["/opt/lab/sync.sh", "/opt/lab/post.sh --verbose --again"]
    assert (tick.schedule, tick.commands) == ("boot+5min | every 1h", ["/usr/bin/tick tick"])
    assert els(got)["lab.jobs.sync"]["technology"] == "systemd timer"
    assert els(got)["lab.jobs.sync"]["metadata"] == {"trigger": "timer", "schedule": "*-*-* 03:00"}


def test_timer_without_a_service_is_drift(got):
    assert drift(got, "timer_without_service") == [("lab.jobs.orphan", "orphan.service not found next to the timer")]
    orphan = next(j for j in got.jobs if j.id == "lab.jobs.orphan")
    assert orphan.commands == []


def test_job_without_touches_differs_from_an_explicit_empty_list(got):
    missing = {item for item, _ in drift(got, "job_without_touches")}
    assert missing == {"lab.jobs.curl", "lab.jobs.healthcheck", "lab.jobs.startup_notify", "lab.jobs.sync",
                       "lab.jobs.tick", "lab.jobs.orphan"}
    assert "lab.jobs.backup" not in missing and "lab.jobs.ping" not in missing


def test_config_job_that_nothing_produced_is_drift(got):
    assert drift(got, "job_config_unmatched") == [("lab.jobs.ghost", "no cron entry or timer produced this job")]


def test_collectors_do_not_create_touch_relations(got):
    assert not [r for r in got.graph.relations if r["from"].startswith("lab.jobs.")]


def test_n8n_workflows_become_elements_with_state_and_triggers(got):
    daily, helper, ingest = (els(got)[f"lab.n8n.{k}"] for k in ("daily_summary", "helper", "ingest"))
    assert (daily["kind"], daily["technology"], daily["tags"]) == ("workflow", "n8n workflow", [])
    assert daily["metadata"] == {"workflow_id": "wf1", "active": True, "triggers": "scheduleTrigger",
                                 "schedule": "0 8 * * *"}
    assert helper["tags"] == ["stopped"]
    assert helper["metadata"]["active"] is False and helper["metadata"]["triggers"] == "webhook"
    assert ingest["metadata"]["schedule"] == "every 15 minutes"
    assert got.webhooks == {"helper-hook-xyz": "lab.n8n.helper"}  # the disabled webhook node is skipped


def test_n8n_ignores_disabled_nodes_and_credentials(got):
    text = json.dumps([got.graph.relations, got.graph.drift])
    for ghost in ("ghost.example", "creds.example", "creds-node.example"):
        assert ghost not in text
    to_api = rels(got, **{"from": "lab.n8n.daily_summary", "to": "lab.api"})
    assert [(r["kind"], r["title"]) for r in to_api] == [("calls", "HTTP")]
    assert "node Chat on a plain API" in to_api[0]["evidence"]


def test_execute_workflow_matches_by_id_or_name_and_reports_the_rest(got):
    sub = [(r["from"], r["to"], r["kind"], r["title"]) for r in rels(got, title="sub-workflow")]
    assert sorted(sub) == [("lab.n8n.daily_summary", "lab.n8n.helper", "calls", "sub-workflow"),
                           ("lab.n8n.ingest", "lab.n8n.helper", "calls", "sub-workflow")]
    assert drift(got, "unresolved_workflow") == [("lab.n8n.ingest", "wf-gone")]


def test_telegram_node_notifies_the_registered_external(got):
    r = rels(got, **{"from": "lab.n8n.daily_summary", "to": "telegram"})
    assert [(x["kind"], x["title"]) for x in r] == [("notifies", "Telegram")]


def test_telegram_node_without_an_external_is_drift(tmp_path):
    def edit(data):
        del data["externals"]
        data["relations"] = []
    c, _ = build(tmp_path, edit)
    assert ("lab.n8n.daily_summary", "api.telegram.org") in drift(c, "unresolved_url")
    assert not rels(c, kind="notifies")


def test_llm_call_needs_an_llm_path_and_an_llm_tagged_target(got):
    to_ollama = {(r["kind"], r["title"]) for r in rels(got, **{"from": "lab.n8n.daily_summary", "to": "gpu.ollama"})}
    assert to_ollama == {("llm", "model call"), ("calls", "HTTP")}
    chat_on_plain_api = rels(got, **{"from": "lab.n8n.daily_summary", "to": "lab.api", "kind": "llm"})
    assert chat_on_plain_api == []


def test_unresolved_urls_and_env_only_urls_are_drift_and_there_is_no_self_edge(got):
    assert ("lab.n8n.daily_summary", "nowhere.example") in drift(got, "unresolved_url")
    assert ("lab.n8n.daily_summary.env_only", "OLLAMA_BASE") in drift(got, "unresolved_env_url")
    assert not [r for r in got.graph.relations if r["from"].startswith("lab.n8n.") and r["to"] == "lab.n8n"]
    assert not any("healthz" in str(d) for d in got.graph.drift)


def test_http_node_calling_another_workflows_webhook_points_at_it_and_secrets_stay_out(got):
    r = rels(got, **{"from": "lab.n8n.ingest", "to": "lab.n8n.helper", "kind": "calls", "title": "HTTP"})
    assert len(r) == 1
    text = json.dumps([got.graph.elements, got.graph.relations, got.graph.drift])
    assert "helper-hook-xyz" not in text and "SECRETTOKEN" not in text
    bot = rels(got, **{"from": "lab.n8n.ingest", "to": "telegram"})
    assert [(x["kind"], x["title"]) for x in bot] == [("calls", "HTTP")]


def test_a_broken_export_fails_only_the_n8n_source(tmp_path):
    c, _ = build(tmp_path, files={"n8n/broken.json": "{not json"})
    n8n = c.graph.sources["n8n"]
    assert n8n["ok"] is False and "broken.json" in n8n["error"] and n8n["count"] == 0
    assert str(tmp_path) not in n8n["error"]
    assert all(s["ok"] for name, s in c.graph.sources.items() if name != "n8n")
    assert not [e for e in els(c) if e.startswith("lab.n8n.")]
    assert any(j.id == "lab.jobs.backup" for j in c.jobs) and "lab.api" in els(c)


def test_a_missing_crontab_fails_only_its_own_source(tmp_path):
    def edit(data):
        data["hosts"]["lab"]["crontab"] = "lab/nope.txt"
    c, _ = build(tmp_path, edit)
    assert c.graph.sources["cron:lab"]["ok"] is False and "nope.txt" in c.graph.sources["cron:lab"]["error"]
    assert c.graph.sources["systemd:lab"]["ok"] and c.graph.sources["compose:lab"]["ok"]
    assert {j.id for j in c.jobs} == {"lab.jobs.sync", "lab.jobs.tick", "lab.jobs.orphan"}


def test_a_broken_compose_file_fails_only_its_host(tmp_path):
    c, _ = build(tmp_path, files={"gpu/docker-compose.yml": "services: [oops"})
    assert c.graph.sources["compose:gpu"]["ok"] is False
    assert c.graph.sources["compose:lab"]["ok"] is True and "lab.api" in els(c)
    assert "gpu.ollama" not in els(c)


def test_powerplatform_kinds_come_from_the_resource_types(got):
    env = "powerplatform.env_sales_dev"
    expected = {
        "powerplatform": "platform", env: "platform", "powerplatform.env_sales_prod": "platform",
        f"{env}.approve_expense": "workflow", "powerplatform.env_sales_prod.archive_receipts": "workflow",
        f"{env}.expense_viewer": "service", f"{env}.helpdesk_agent": "agent",
        "powerplatform.connectors.sharepointonline": "external", "powerplatform.connectors.teams": "external",
    }
    assert {k: els(got)[k]["kind"] for k in expected} == expected
    assert els(got)[f"{env}.approve_expense"]["technology"] == "cloud flow"
    assert els(got)["powerplatform.env_sales_prod.archive_receipts"]["technology"] == "agent flow"
    assert els(got)[f"{env}.expense_viewer"]["technology"] == "canvas app"
    assert els(got)["powerplatform.connectors.teams"]["title"] == "Microsoft Teams"
    assert "powerplatform.connectors.sharepointonline" in els(got) and not [
        e for e in els(got) if e.startswith("powerplatform.connectors.shared_")]


def test_connector_relations_follow_the_catalog_methods(got):
    flow = "powerplatform.env_sales_dev.approve_expense"
    out = {(r["to"].rsplit(".", 1)[1], r["kind"], r["title"]) for r in got.graph.relations if r["from"] == flow}
    assert out == {("sharepointonline", "writes", "PostItem"), ("sharepointonline", "reads", "GetItems"),
                   ("teams", "writes", "PostMessage"), ("mystery", "calls", "DoThing")}
    assert all(r["verified"] == "config" for r in got.graph.relations if r["source"] == "powerplatform")
    app = [r for r in got.graph.relations if r["from"] == "powerplatform.env_sales_dev.expense_viewer"]
    assert [(r["kind"], r["title"]) for r in app] == [("reads", "GetItems")]
    assert drift(got, "connector_methods_unknown") == [("powerplatform.connectors.mystery", "the catalog has no method for: DoThing")]


def test_the_trigger_connector_points_at_its_flow(got):
    trig = rels(got, **{"to": "powerplatform.env_sales_dev.approve_expense"})
    assert [(r["from"], r["kind"], r["title"]) for r in trig] == [
        ("powerplatform.connectors.sharepointonline", "calls", "trigger: GetOnNewItems")]


def test_truncated_inventory_is_drift(tmp_path):
    def edit(data):
        data["powerplatform"]["inventory"] = "pp/inventory-1.json"
    c, _ = build(tmp_path, edit)
    assert drift(c, "inventory_truncated") == [
        ("powerplatform", "4 of 8 records; export every page (follow skipToken)")]


def test_complete_inventory_has_no_truncation_drift(got):
    assert drift(got, "inventory_truncated") == []


def test_unknown_types_and_missing_environments_are_drift(got):
    assert drift(got, "unknown_resource_type") == [("microsoft.powerpages/sites", "not modelled by this collector")]
    orphan = "powerplatform.env_unknown.orphan_flow"
    assert els(got)[orphan]["kind"] == "workflow" and els(got)["powerplatform.env_unknown"]["kind"] == "platform"
    assert drift(got, "resource_without_environment") == [(orphan, "its environment is not in the inventory")]


def test_no_person_field_reaches_the_model(got):
    finalize(got.graph)
    text = json.dumps(to_json(got.graph))
    assert "Sales (Dev)" in text and "Approve expense" in text
    for person in PERSON_STRINGS:
        assert person not in text


def test_a_failing_powerplatform_input_fails_only_that_source(tmp_path):
    c, _ = build(tmp_path, files={"pp/inventory-3.json": '{"hello": 1}'})
    assert c.graph.sources["powerplatform"]["ok"] is False
    assert "inventory-3.json" in c.graph.sources["powerplatform"]["error"]
    assert c.graph.sources["n8n"]["ok"] is True


def test_env_url_with_a_model_api_path_to_an_llm_service_is_an_llm_relation(tmp_path):
    compose = """services:
  app:
    image: ghcr.io/example/app:1
    environment:
      MODEL_URL: http://gateway:4000/v1/chat/completions
      GATEWAY_HEALTH: http://gateway:4000/health
  gateway:
    image: ghcr.io/berriai/litellm:main
"""
    c, _ = build(tmp_path, files={"lab/docker-compose.yml": compose})
    got = sorted((r["kind"], r["title"]) for r in rels(c, **{"from": "lab.app", "to": "lab.gateway"}))
    assert got == [("calls", "GATEWAY_HEALTH"), ("llm", "MODEL_URL")]


def test_a_connector_without_operations_is_a_documented_gap_not_an_unknown_method():
    from witnessmap.collectors.powerplatform import CONNECTORS, _connector_relations
    from witnessmap.model import Graph

    g, used, unknown = Graph(), set(), {}
    _connector_relations(g, "powerplatform.env_x.app", "Asset app", {"connectorId": "shared_commondataserviceforapps",
                         "operations": []}, {}, used, unknown)
    assert [(r["kind"], r["title"]) for r in g.relations] == [("calls", "operations not reported")]
    assert unknown == {}
    assert [d["kind"] for d in g.drift] == ["connector_operations_not_reported"]
    assert g.drift[0]["item"] == f"powerplatform.env_x.app -> {CONNECTORS}.commondataserviceforapps"
