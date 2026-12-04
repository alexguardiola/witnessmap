import json
import textwrap
import time
from pathlib import Path

import pytest

from witnessmap.collectors import kubernetes
from witnessmap.config import Config
from witnessmap.model import Graph, finalize, to_json, validate_model
from witnessmap.emit import default_spec, spec_kinds
from witnessmap.resolve import Resolver

FIXTURES = Path(__file__).parent / "fixtures" / "kubernetes"
KINDS = spec_kinds(default_spec())


def run(root, manifests="*.yaml", **extra):
    cfg = Config(root / "witnessmap.yaml", {"project": "t", "kubernetes": {"manifests": manifests, **extra}})
    g, resolver = Graph(), Resolver()
    count = kubernetes.collect(cfg, g, resolver)
    return g, resolver, count


@pytest.fixture
def fx():
    return run(FIXTURES)


def rels(g, **match):
    return [r for r in g.relations if all(r[k] == v for k, v in match.items())]


def drift(g, kind):
    return sorted((d["item"], d["detail"]) for d in g.drift if d["kind"] == kind)


def write(tmp_path, text, name="m.yaml"):
    (tmp_path / name).write_text(textwrap.dedent(text))
    return tmp_path


def test_cluster_and_namespaces(fx):
    g = fx[0]
    assert g.elements["cluster"]["kind"] == "host"
    assert g.elements["cluster.shop"]["kind"] == "group"
    assert g.elements["cluster.default"]["kind"] == "group"
    assert g.elements["cluster.default.agent"]["kind"] == "service"


def test_cluster_id_and_title_from_config(tmp_path):
    write(tmp_path, "kind: Pod\nmetadata: {name: p}\nspec: {containers: [{name: c, image: x}]}\n")
    g, _, _ = run(tmp_path, cluster="Prod East", title="Production")
    assert g.elements["prod_east"]["title"] == "Production"
    assert "prod_east.default.p" in g.elements


def test_workloads_and_metadata(fx):
    g = fx[0]
    api = g.elements["cluster.shop.notes_api"]
    assert api["kind"] == "service"
    assert api["technology"] == "acorn/notes-api:1.4.0"
    assert api["metadata"] == {"workload": "Deployment", "replicas": 3, "namespace": "shop"}
    assert g.elements["cluster.shop.debug"]["metadata"]["workload"] == "Pod"
    assert g.elements["cluster.shop.migrate"]["metadata"]["workload"] == "Job"
    assert g.elements["cluster.default.agent"]["metadata"]["workload"] == "DaemonSet"


def test_known_database_images_are_datastores(fx):
    g = fx[0]
    assert g.elements["cluster.shop.db"]["kind"] == "datastore"
    assert g.elements["cluster.shop.db"]["metadata"]["workload"] == "StatefulSet"
    assert g.elements["cluster.shop.cache"]["kind"] == "datastore"
    assert g.elements["cluster.shop.cache"]["technology"] == "library/redis:7"


def test_cronjob_is_a_job(fx):
    job = fx[0].elements["cluster.shop.nightly_report"]
    assert job["kind"] == "job"
    assert job["metadata"]["trigger"] == "cronjob" and job["metadata"]["schedule"] == "0 3 * * *"
    assert "stopped" in job["tags"]


def test_cronjob_not_suspended_has_no_stopped_tag(tmp_path):
    write(tmp_path, """
        kind: CronJob
        metadata: {name: tick}
        spec: {schedule: "* * * * *", jobTemplate: {spec: {template: {spec: {containers: [{name: c, image: x}]}}}}}
    """)
    job = run(tmp_path)[0].elements["cluster.default.tick"]
    assert job["kind"] == "job" and "stopped" not in job["tags"]


def test_services_register_names_in_the_resolver(fx):
    resolver = fx[1]
    target = "cluster.shop.notes_api"
    for name in ("notes-api", "notes-api.shop", "notes-api.shop.svc", "notes-api.shop.svc.cluster.local"):
        assert resolver.host(name) == target
        assert resolver.host(name + ":80") == target


def test_service_without_workload_is_drift(fx):
    assert drift(fx[0], "service_without_workload") == [("shop/orphan", "")]
    assert "cluster.shop.orphan" not in fx[0].elements


def test_external_name_services(fx):
    g, resolver, _ = fx
    assert drift(g, "unresolved_external_name") == [("shop/ext-billing", "billing.example.com"),
                                                   ("shop/ext-unknown", "mystery.example.org")]
    assert resolver.host("ext-billing.shop.svc") is None


def test_external_name_resolves_through_the_resolver(tmp_path):
    write(tmp_path, """
        kind: Service
        metadata: {name: pay, namespace: a}
        spec: {type: ExternalName, externalName: billing.example.com}
    """)
    cfg = Config(tmp_path / "w.yaml", {"project": "t", "kubernetes": {"manifests": "*.yaml"}})
    resolver = Resolver()
    resolver.add_domain("example.com", "stripe")
    g = Graph()
    kubernetes.collect(cfg, g, resolver)
    assert resolver.host("pay.a.svc.cluster.local") == "stripe"
    assert not drift(g, "unresolved_external_name")


def test_ingress_routes_to_workloads(fx):
    g = fx[0]
    ing = g.elements["cluster.shop.web"]
    assert ing["kind"] == "proxy"
    [r] = rels(g, **{"from": "cluster.shop.web", "to": "cluster.shop.notes_api"})
    assert (r["kind"], r["title"], r["verified"]) == ("routes", "notes.example.com", "config")
    assert r["evidence"] == "network.yaml: Ingress/web"
    [s] = rels(g, **{"from": "cluster.shop.web", "to": "cluster.shop.search"})
    assert s["title"] == "*"


def test_unknown_backend_is_drift(fx):
    assert ("shop/web", "ghost") in drift(fx[0], "unresolved_backend")


def test_httproute_routes(fx):
    g = fx[0]
    assert g.elements["cluster.shop.api_route"]["kind"] == "proxy"
    [r] = rels(g, **{"from": "cluster.shop.api_route", "to": "cluster.shop.gateway"})
    assert (r["kind"], r["title"], r["verified"]) == ("routes", "api.example.com", "config")
    assert r["evidence"] == "network.yaml: HTTPRoute/api-route"


def test_env_urls_become_calls(fx):
    g = fx[0]
    [r] = rels(g, **{"from": "cluster.shop.notes_api", "to": "cluster.shop.search", "kind": "calls"})
    assert r["title"] == "SEARCH_URL" and r["verified"] == "config"
    assert r["evidence"] == "apps.yaml: Deployment/notes-api env SEARCH_URL"


def test_bare_hostport_values_in_known_keys(fx):
    g = fx[0]
    [db] = rels(g, **{"from": "cluster.shop.notes_api", "to": "cluster.shop.db"})
    assert (db["kind"], db["title"]) == ("calls", "DB_HOST")
    [cache] = rels(g, **{"from": "cluster.shop.notes_api", "to": "cluster.shop.cache"})
    assert cache["title"] == "CACHE_ADDR"
    assert not [r for r in g.relations if r["title"] == "PLAIN"]


def test_model_call_kind_when_target_is_tagged(tmp_path):
    write(tmp_path, """
        kind: Pod
        metadata: {name: client}
        spec: {containers: [{name: c, image: x, env: [{name: LLM_URL, value: "http://brain/v1/chat/completions"}]}]}
    """)
    cfg = Config(tmp_path / "w.yaml", {"project": "t", "kubernetes": {"manifests": "*.yaml"}})
    g, resolver = Graph(), Resolver()
    g.add("ai", "llmgateway", "AI", "t", tags=["llm"])
    resolver.add_name("brain", "ai")
    kubernetes.collect(cfg, g, resolver)
    [r] = rels(g, title="LLM_URL")
    assert (r["kind"], r["to"]) == ("llm", "ai")


def test_configmap_env_is_read_and_secret_never(fx):
    g = fx[0]
    assert rels(g, title="SEARCH_URL")
    dump = json.dumps({"e": g.elements, "r": g.relations, "d": g.drift})
    for leak in ("FAKE-hunter2", "FAKE-token", "leak.example.com", "DB_PASSWORD", "notes-secret"):
        assert leak not in dump


def test_unresolved_env_url_keeps_only_host_and_port(fx):
    items = drift(fx[0], "unresolved_env_url")
    assert ("cluster.shop.notes_api.BILLING_URL", "billing.example.com:8443") in items
    dump = json.dumps(fx[0].drift)
    assert "FAKE-abc" not in dump and "/pay" not in dump and "secret-query" not in dump


def test_env_resolves_short_names_in_own_namespace_first(tmp_path):
    write(tmp_path, """
        kind: List
        items:
          - {kind: Pod, metadata: {name: a1, namespace: one, labels: {n: a}}, spec: {containers: [{name: c, image: x}]}}
          - {kind: Pod, metadata: {name: a2, namespace: two, labels: {n: a}}, spec: {containers: [{name: c, image: x}]}}
          - {kind: Service, metadata: {name: a, namespace: one}, spec: {selector: {n: a}}}
          - {kind: Service, metadata: {name: a, namespace: two}, spec: {selector: {n: a}}}
          - kind: Pod
            metadata: {name: cli, namespace: two}
            spec: {containers: [{name: c, image: x, env: [{name: A_SERVICE, value: a}]}]}
    """)
    g, _, _ = run(tmp_path)
    assert [r["to"] for r in rels(g, **{"from": "cluster.two.cli"})] == ["cluster.two.a2"]


def test_network_policy_is_skipped(fx):
    g = fx[0]
    assert "cluster.shop.deny" not in g.elements
    assert not [d for d in g.drift if "deny" in d["item"] or d["item"] == "NetworkPolicy"]


def test_unknown_kinds_are_counted_in_drift(fx):
    assert drift(fx[0], "unknown_manifest_kind") == [("Widget", "2")]


def test_ids_unique_and_never_reserved(tmp_path):
    write(tmp_path, """
        kind: List
        items:
          - {kind: Pod, metadata: {name: view}, spec: {containers: [{name: c, image: x}]}}
          - {kind: Pod, metadata: {name: Web_App}, spec: {containers: [{name: c, image: x}]}}
          - {kind: Pod, metadata: {name: web-app}, spec: {containers: [{name: c, image: x}]}}
          - {kind: Ingress, metadata: {name: web-app}, spec: {}}
    """)
    g, _, _ = run(tmp_path)
    ids = {e for e in g.elements if e.startswith("cluster.default.")}
    assert ids == {"cluster.default.view_", "cluster.default.web_app", "cluster.default.web_app_2",
                   "cluster.default.web_app_3"}


def test_count_is_elements_plus_relations(fx):
    g, _, count = fx
    assert count == len(g.elements) + len(g.relations)


def test_whole_fixture_validates(fx):
    g = fx[0]
    finalize(g)
    assert validate_model(to_json(g), *KINDS) == []


def test_no_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        run(tmp_path)


def test_invalid_yaml_raises(tmp_path):
    write(tmp_path, "kind: [unclosed\n  - : :\n")
    with pytest.raises(Exception) as exc:
        run(tmp_path)
    assert "yaml" in type(exc.value).__module__.lower()


def test_hostile_documents_become_notes(tmp_path):
    write(tmp_path, """
        ---
        ---
        - a
        - b
        ---
        just a scalar
        ---
        kind: Deployment
        ---
        kind: Deployment
        metadata: {name: ok}
        spec: {template: "not a mapping"}
        ---
        kind: List
        items: [1, null, {kind: Pod, metadata: {name: fine}, spec: {containers: [{name: c, image: x}, "bad"]}}]
        ---
        kind: Pod
        metadata: [1]
        spec: {containers: [{name: c, image: x, env: [{name: A_HOST}, 5, {name: B_URL, value: null}]}]}
    """)
    g, _, _ = run(tmp_path)
    assert "cluster.default.fine" in g.elements and "cluster.default.ok" in g.elements
    kinds = {d["kind"] for d in g.drift}
    assert "unparsed_manifest" in kinds


def test_secret_data_never_in_graph_alone(tmp_path):
    write(tmp_path, """
        kind: Secret
        metadata: {name: s}
        data: {password: RkFLRS1wYXNz}
        stringData: {url: "http://FAKE-secret.example.com"}
    """)
    g, _, _ = run(tmp_path)
    dump = json.dumps({"e": g.elements, "r": g.relations, "d": g.drift})
    assert "RkFLRS1wYXNz" not in dump and "FAKE-secret" not in dump
    assert not [d for d in g.drift if d["kind"] == "unknown_manifest_kind"]


def test_two_thousand_documents_are_fast(tmp_path):
    docs = []
    for i in range(1000):
        docs.append(f"kind: Deployment\nmetadata: {{name: app{i}, namespace: n{i % 10}}}\n"
                    f"spec: {{template: {{metadata: {{labels: {{a: app{i}}}}}, spec: {{containers: "
                    f"[{{name: c, image: x, env: [{{name: P_SERVICE, value: app{(i + 1) % 1000}}}]}}]}}}}}}\n")
        docs.append(f"kind: Service\nmetadata: {{name: app{i}, namespace: n{i % 10}}}\nspec: {{selector: {{a: app{i}}}}}\n")
    (tmp_path / "big.yaml").write_text("---\n".join(docs))
    start = time.time()
    g, _, _ = run(tmp_path)
    assert time.time() - start < 10
    assert len([e for e in g.elements.values() if e["kind"] == "service"]) == 1000


def test_a_yaml_error_never_quotes_the_file_and_a_bare_value_is_not_reported(tmp_path):
    import json as _json
    from witnessmap.cli import main
    (tmp_path / "k8s").mkdir()
    (tmp_path / "witnessmap.yaml").write_text("project: p\nkubernetes: {manifests: 'k8s/*.yaml'}\ninvariants: {sources_nonempty: false}\n")
    (tmp_path / "k8s" / "a.yaml").write_text('kind: Secret\ndata: "x not-a-real-password-123456\n')
    assert main(["generate", "-c", str(tmp_path / "witnessmap.yaml"), "-o", str(tmp_path / "out")]) == 2
    out = (tmp_path / "out" / "model.json").read_text() + (tmp_path / "out" / "report.html").read_text()
    assert "not-a-real" not in out and "invalid YAML at line" in _json.loads((tmp_path / "out" / "model.json").read_text())["sources"]["kubernetes"]["error"]

    (tmp_path / "k8s" / "a.yaml").write_text(
        "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: app}\nspec:\n  template:\n    spec:\n      containers:\n"
        "        - name: app\n          image: ghcr.io/example/app:1\n          env:\n"
        "            - {name: LICENSE_SERVICE, value: not-a-real-password-123456}\n"
        "            - {name: QUEUE_HOST, value: 'queue.internal.example.net:5672'}\n")
    assert main(["generate", "-c", str(tmp_path / "witnessmap.yaml"), "-o", str(tmp_path / "out")]) == 0
    model = _json.loads((tmp_path / "out" / "model.json").read_text())
    assert "not-a-real" not in _json.dumps(model)
    assert [d["detail"] for d in model["drift"] if d["kind"] == "unresolved_env_url"] == ["queue.internal.example.net:5672"]
