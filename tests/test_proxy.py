import re
import shutil
import time
from pathlib import Path

import pytest
import yaml

from witnessmap.collectors import compose
from witnessmap.collectors.compose import ComposeHost
from witnessmap.collectors.proxy import collect_caddy, collect_nginx, collect_traefik
from witnessmap.config import Config
from witnessmap.model import Graph
from witnessmap.resolve import Resolver

FIX = Path(__file__).parent / "fixtures" / "proxy"
SERVICES = yaml.safe_load("""
caddy: {image: "caddy:2"}
nginx: {image: "docker.io/library/nginx:1.27"}
web: {image: example/web}
notes-api: {image: example/notes-api}
ws: {image: example/ws}
acorn-health: {image: example/health}
php-fpm: {image: php:8-fpm}
rpc: {image: example/rpc}
uwsgi: {image: example/uwsgi}
""")


def world(services=SERVICES, host="acorn"):
    g, resolver = Graph(), Resolver()
    ch = ComposeHost(host, "docker-compose.yml", dict(services))
    compose.add_services(g, resolver, ch)
    return g, resolver, ch


def cfg_for(tmp_path, files=None):
    root = tmp_path / "cfg"
    shutil.copytree(FIX, root, dirs_exist_ok=True)
    for name, content in (files or {}).items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content if isinstance(content, bytes) else content.encode())
    return Config(root / "witnessmap.yaml", {"project": "acorn"}), root


def line_of(path, needle, nth=1):
    hits = [i for i, text in enumerate(Path(path).read_text().splitlines(), 1) if needle in text]
    return hits[nth - 1]


def routes(g):
    return [r for r in g.relations if r["kind"] == "routes"]


def edge(g, dst, title):
    hits = [r for r in routes(g) if r["to"] == dst and r["title"] == title]
    assert len(hits) == 1, (dst, title, [(r["to"], r["title"]) for r in routes(g)])
    return hits[0]


def drift(g, kind):
    return [(d["item"], d["detail"]) for d in g.drift if d["kind"] == kind]


@pytest.fixture
def caddy(tmp_path):
    cfg, root = cfg_for(tmp_path)
    g, resolver, _ = world()
    n = collect_caddy(cfg, g, resolver, "acorn", {"caddyfile": "caddy/Caddyfile"})
    return g, n, root / "caddy"


def test_caddy_routes_every_site_address_and_upstream(caddy):
    g, n, _ = caddy
    assert n == 10 and len(routes(g)) == 10
    assert {r["from"] for r in routes(g)} == {"acorn.caddy"}
    assert {r["to"] for r in routes(g)} == {"acorn.web", "acorn.notes_api", "acorn.ws", "acorn.acorn_health"}
    for title in ("notes.example.com", "api.example.com"):
        for dst in ("acorn.notes_api", "acorn.web", "acorn.ws", "acorn.acorn_health"):
            edge(g, dst, title)


def test_caddy_relation_is_config_fact_with_file_line_evidence(caddy):
    g, _, d = caddy
    r = edge(g, "acorn.notes_api", "notes.example.com")
    assert (r["verified"], r["source"]) == ("config", "caddy:notes.example.com")
    assert r["evidence"] == f"Caddyfile:{line_of(d / 'Caddyfile', 'notes-api:3000')}"
    assert edge(g, "acorn.web", "www.example.org")["evidence"] == f"Caddyfile:{line_of(d / 'Caddyfile', 'web:8080')}"


def test_caddy_env_default_resolves_and_nested_blocks_are_walked(caddy):
    g, _, _ = caddy
    edge(g, "acorn.web", "www.example.org")
    edge(g, "acorn.ws", "api.example.com")


def test_caddy_import_of_a_file_and_a_snippet(caddy):
    g, _, d = caddy
    r = edge(g, "acorn.web", "extra.example.com")
    assert r["evidence"] == "sites/extra.caddy:2"
    s = edge(g, "acorn.acorn_health", "notes.example.com")
    assert s["evidence"] == f"Caddyfile:{line_of(d / 'Caddyfile', 'acorn-health')}"


def test_caddy_unresolved_and_dynamic_upstreams_are_drift(caddy):
    g, _, _ = caddy
    assert ("acorn.caddy -> notes-api-2:3000", "Caddyfile:" + str(line_of(FIX / "caddy/Caddyfile", "notes-api-2"))) \
        in drift(g, "unresolved_upstream")
    assert [i for i, _ in drift(g, "unresolved_upstream")].count("acorn.caddy -> ghost:7000") == 1
    assert len(drift(g, "dynamic_upstream")) == 2


def test_caddy_proxy_element_prefers_the_compose_caddy_service(caddy):
    g, _, _ = caddy
    assert "acorn.proxy" not in g.elements


def test_caddy_creates_a_proxy_element_when_no_service_runs_caddy(tmp_path):
    cfg, _ = cfg_for(tmp_path)
    g, resolver, _ = world({"web": {"image": "example/web"}})
    collect_caddy(cfg, g, resolver, "acorn", {"caddyfile": "caddy/Caddyfile"})
    assert g.elements["acorn.proxy"]["kind"] == "proxy"
    assert edge(g, "acorn.web", "www.example.org")["from"] == "acorn.proxy"


def test_caddy_explicit_proxy_service_wins(tmp_path):
    cfg, _ = cfg_for(tmp_path)
    g, resolver, _ = world({"edge": {"image": "example/edge"}, "web": {"image": "example/web"}})
    collect_caddy(cfg, g, resolver, "acorn", {"caddyfile": "caddy/Caddyfile", "proxy": "edge"})
    assert edge(g, "acorn.web", "www.example.org")["from"] == "acorn.edge"
    assert "acorn.proxy" not in g.elements


def test_caddy_missing_file_raises(tmp_path):
    cfg, _ = cfg_for(tmp_path)
    g, resolver, _ = world()
    with pytest.raises(OSError):
        collect_caddy(cfg, g, resolver, "acorn", {"caddyfile": "caddy/nope"})


def run_caddy(tmp_path, text, files=None):
    cfg, _ = cfg_for(tmp_path, {"c/Caddyfile": text, **(files or {})})
    g, resolver, _ = world()
    n = collect_caddy(cfg, g, resolver, "acorn", {"caddyfile": "c/Caddyfile"})
    return g, n


def test_caddy_single_upstream_forms_and_matcher(tmp_path):
    g, n = run_caddy(tmp_path, "a.example.com {\n  reverse_proxy /x/* web:8080 {\n    to ws:9000\n  }\n}\n")
    assert n == 2
    edge(g, "acorn.web", "a.example.com")
    edge(g, "acorn.ws", "a.example.com")


def test_caddy_single_site_without_braces(tmp_path):
    g, n = run_caddy(tmp_path, ":80\nreverse_proxy web:8080\n")
    assert n == 1
    edge(g, "acorn.web", ":80")


def test_caddy_scheme_and_port_stripping_on_site_title(tmp_path):
    g, n = run_caddy(tmp_path, "https://a.example.com:8443 {\n reverse_proxy web:1\n}\n")
    assert n == 1
    edge(g, "acorn.web", "a.example.com:8443")


def test_caddy_import_loop_terminates(tmp_path):
    files = {"c/a.caddy": "import b.caddy\n", "c/b.caddy": "import a.caddy\nx.example.com {\n reverse_proxy web:1\n}\n"}
    g, n = run_caddy(tmp_path, "import a.caddy\n", files)
    assert n == 1


def test_caddy_snippet_loop_terminates(tmp_path):
    g, n = run_caddy(tmp_path, "(a) {\n import a\n reverse_proxy web:1\n}\nx.example.com {\n import a\n}\n")
    assert n == 1


def test_caddy_import_outside_config_dir_is_refused(tmp_path):
    g, n = run_caddy(tmp_path, "import ../../../../etc/passwd\nimport /etc/hostname\nx.example.com {\n reverse_proxy web:1\n}\n")
    assert n == 1
    found = drift(g, "unparsed_proxy_block")
    assert len(found) == 2 and all(i.startswith("Caddyfile:") for i, _ in found)
    assert "passwd" not in str(g.drift)


@pytest.mark.parametrize("text", [
    "", "\n\n# only a comment\n", "a.example.com {\n reverse_proxy web:1\n", "}\n}\na {\n}\n", "{{{{\n", "a {\n  reverse_proxy\n}\n",
    '"unterminated {\n reverse_proxy "web:1\n', "a { reverse_proxy web:1 }\n",
])
def test_caddy_odd_syntax_never_raises(tmp_path, text):
    g, n = run_caddy(tmp_path, text)
    assert n in (0, 1)


def test_caddy_unbalanced_braces_are_drift(tmp_path):
    g, n = run_caddy(tmp_path, "a.example.com {\n reverse_proxy web:1\n")
    assert n == 1 and drift(g, "unparsed_proxy_block")
    g, n = run_caddy(tmp_path, "a.example.com {\n reverse_proxy web:1\n}\n}\n")
    assert n == 1 and drift(g, "unparsed_proxy_block")


def test_caddy_binary_garbage(tmp_path):
    g, n = run_caddy(tmp_path, bytes(range(256)) * 40 + b"\x00\xff{\n}\n")
    assert n == 0


def test_caddy_5000_line_file_is_fast(tmp_path):
    text = "".join(f"s{i}.example.com {{\n reverse_proxy web:{1000 + i % 50}\n}}\n" for i in range(1666))
    t = time.time()
    g, n = run_caddy(tmp_path, text)
    assert n == 1666 and time.time() - t < 10


def test_caddy_deep_nesting_does_not_overflow(tmp_path):
    g, n = run_caddy(tmp_path, "a.example.com {\n" + "handle {\n" * 3000 + "reverse_proxy web:1\n" + "}\n" * 3000 + "}\n")
    assert n == 1


def test_caddy_evidence_never_carries_credentials_or_query(tmp_path):
    g, _ = run_caddy(tmp_path, "a.example.com {\n reverse_proxy https://" + USERINFO + "ghost:9000\n}\n")
    assert "hunter2" not in str(g.drift) + str(g.relations)


@pytest.fixture
def nginx(tmp_path):
    cfg, root = cfg_for(tmp_path)
    g, resolver, _ = world()
    n = collect_nginx(cfg, g, resolver, "acorn", {"nginx": "nginx/nginx.conf"})
    return g, n, root / "nginx"


def test_nginx_routes_per_server_name_and_location(nginx):
    g, n, _ = nginx
    assert n == 10
    assert {r["from"] for r in routes(g)} == {"acorn.nginx"}
    for title in ("notes.example.com", "docs.example.com"):
        for dst in ("acorn.notes_api", "acorn.web", "acorn.php_fpm", "acorn.rpc", "acorn.uwsgi"):
            edge(g, dst, title)


def test_nginx_relation_fields(nginx):
    g, _, d = nginx
    r = edge(g, "acorn.web", "notes.example.com")
    assert (r["verified"], r["source"]) == ("config", "nginx:notes.example.com")
    assert r["evidence"] == f"conf.d/notes.conf:{line_of(d / 'conf.d/notes.conf', 'web:8080')}"
    assert edge(g, "acorn.php_fpm", "docs.example.com")["technology"] == "fastcgi_pass"


def test_nginx_upstream_group_fans_out_and_flags_unknown_member(nginx):
    g, _, _ = nginx
    assert ("acorn.nginx -> notes-api-b:3000", "conf.d/notes.conf:" + str(line_of(FIX / "nginx/conf.d/notes.conf", "notes_pool"))) \
        in drift(g, "unresolved_upstream")


def test_nginx_variable_socket_and_unknown_host_are_drift(nginx):
    g, _, _ = nginx
    assert len(drift(g, "dynamic_upstream")) == 1
    items = [i for i, _ in drift(g, "unresolved_upstream")]
    assert "acorn.nginx -> ghost:9000" in items
    assert any("unix" in d for _, d in drift(g, "unresolved_upstream"))
    assert "abc123" not in str(g.drift) + str(g.relations)


def test_nginx_credentials_in_an_upstream_url_never_reach_the_graph(tmp_path):
    g, _ = run_nginx(tmp_path, "server { server_name a.example.com; location / { proxy_pass http://" + USERINFO + "ghost:9000/x; } }")
    assert "acorn.nginx -> ghost:9000" in [i for i, _ in drift(g, "unresolved_upstream")]
    assert "hunter2" not in str(g.drift) + str(g.relations)


def test_nginx_commented_proxy_pass_is_ignored(nginx):
    g, _, _ = nginx
    assert not any("commented" in str(d) for d in g.drift)


def test_nginx_directory_reads_conf_files(tmp_path):
    cfg, _ = cfg_for(tmp_path)
    g, resolver, _ = world()
    n = collect_nginx(cfg, g, resolver, "acorn", {"nginx": "nginx/conf.d"})
    assert n == 8 and len(routes(g)) == 8


def test_nginx_proxy_element_rules(tmp_path):
    cfg, _ = cfg_for(tmp_path)
    g, resolver, _ = world({"web": {"image": "example/web"}})
    collect_nginx(cfg, g, resolver, "acorn", {"nginx": "nginx/nginx.conf"})
    assert g.elements["acorn.proxy"]["kind"] == "proxy"
    g, resolver, _ = world({"gw": {"image": "example/gw"}, "web": {"image": "example/web"}})
    collect_nginx(cfg, g, resolver, "acorn", {"nginx": "nginx/nginx.conf", "proxy": "gw"})
    assert {r["from"] for r in routes(g)} == {"acorn.gw"}


def test_nginx_missing_file_raises(tmp_path):
    cfg, _ = cfg_for(tmp_path)
    g, resolver, _ = world()
    with pytest.raises(OSError):
        collect_nginx(cfg, g, resolver, "acorn", {"nginx": "nginx/none.conf"})


# Built at run time so that no credential-shaped URL sits in the repository for secret scanners to flag.
USERINFO = "user:" + "hunter2" + "@"


def run_nginx(tmp_path, text, files=None):
    cfg, _ = cfg_for(tmp_path, {"n/nginx.conf": text, **(files or {})})
    g, resolver, _ = world()
    return g, collect_nginx(cfg, g, resolver, "acorn", {"nginx": "n/nginx.conf"})


def test_nginx_quoted_strings_and_braces_in_quotes(tmp_path):
    g, n = run_nginx(tmp_path, 'server { server_name "a.example.com"; location ~ "^/x{2}" { proxy_pass "http://web:80"; } }')
    assert n == 1
    edge(g, "acorn.web", "a.example.com")


def test_nginx_variable_in_uri_only_is_still_static(tmp_path):
    g, n = run_nginx(tmp_path, "server { server_name a.example.com; location / { proxy_pass http://web:80$request_uri; } }")
    assert n == 1 and not drift(g, "dynamic_upstream")


def test_nginx_braced_variable_is_dynamic(tmp_path):
    g, n = run_nginx(tmp_path, "server { server_name a; location / { proxy_pass http://${backend}:80; } }")
    assert n == 0 and len(drift(g, "dynamic_upstream")) == 1


def test_nginx_server_without_name(tmp_path):
    g, n = run_nginx(tmp_path, "server { location / { proxy_pass http://web:80; } }")
    assert n == 1


def test_nginx_include_loop_terminates(tmp_path):
    files = {"n/a.conf": "include b.conf;\n", "n/b.conf": "include a.conf;\nserver { server_name x; location / { proxy_pass http://web; } }"}
    g, n = run_nginx(tmp_path, "include a.conf;\n", files)
    assert n == 1


def test_nginx_include_outside_config_dir_is_refused(tmp_path):
    g, n = run_nginx(tmp_path, "include ../../../../etc/passwd;\ninclude /etc/hostname;\n"
                     "server { server_name a; location / { proxy_pass http://web; } }")
    assert n == 1
    found = drift(g, "unparsed_proxy_block")
    assert len(found) == 2 and "passwd" not in str(g.drift)


@pytest.mark.parametrize("text", [
    "", "# nothing\n", "server {", "}}}", "server { location / { proxy_pass ; } }", "server { proxy_pass http://web:80 }",
    "{ { {", 'server { server_name "unterminated; }', "include ;",
])
def test_nginx_odd_syntax_never_raises(tmp_path, text):
    g, n = run_nginx(tmp_path, text)
    assert n <= 1


def test_nginx_unbalanced_braces_are_drift(tmp_path):
    g, n = run_nginx(tmp_path, "server { server_name a; location / { proxy_pass http://web:80;")
    assert n == 1 and drift(g, "unparsed_proxy_block")
    g, n = run_nginx(tmp_path, "server { server_name a; }\n}\n")
    assert drift(g, "unparsed_proxy_block")


def test_nginx_binary_garbage(tmp_path):
    g, n = run_nginx(tmp_path, bytes(range(256)) * 40 + b"\x00\xff{;}\n")
    assert n == 0


def test_nginx_5000_line_file_is_fast(tmp_path):
    text = "".join(f"server {{\n server_name s{i}.example.com;\n location / {{ proxy_pass http://web:{i % 50 + 1}; }}\n}}\n"
                   for i in range(1250))
    t = time.time()
    g, n = run_nginx(tmp_path, text)
    assert n == 1250 and time.time() - t < 10


def test_nginx_deep_nesting_does_not_overflow(tmp_path):
    g, n = run_nginx(tmp_path, "server { server_name a;" + "location /x {" * 3000 + "proxy_pass http://web;" + "}" * 3001)
    assert n == 1


TRAEFIK = yaml.safe_load("""
traefik: {image: "traefik:v3.1"}
notes-api:
  image: example/notes-api
  labels:
    - traefik.enable=true
    - traefik.http.routers.notes.rule=Host(`notes.example.com`) || Host(`api.example.com`)
    - traefik.http.services.notes.loadbalancer.server.port=3000
web:
  image: example/web
  labels:
    traefik.http.routers.web.rule: "HostRegexp(`^.+\\\\.example\\\\.org$`) && PathPrefix(`/x`)"
    traefik.http.routers.web.service: web-svc
    traefik.http.services.web-svc.loadBalancer.server.port: 8080
hidden:
  image: example/hidden
  labels: [traefik.enable=false, "traefik.http.routers.h.rule=Host(`h.example.com`)"]
other:
  image: example/other
  labels: ["traefik.http.routers.o.rule=Host(`o.example.com`)", "traefik.http.routers.o.service=elsewhere@file"]
dash:
  image: example/dash
  labels: ["traefik.http.routers.d.rule=Host(`d.example.com`)", "traefik.http.routers.d.service=api@internal"]
plain: {image: example/plain}
""")


def test_traefik_routes_from_labels():
    g, resolver, ch = world(TRAEFIK)
    n = collect_traefik(g, resolver, ch)
    assert n == 3 and {r["from"] for r in routes(g)} == {"acorn.traefik"}
    for title in ("notes.example.com", "api.example.com"):
        r = edge(g, "acorn.notes_api", title)
        assert (r["verified"], r["source"]) == ("config", f"traefik:{title}")
        assert r["evidence"].startswith("docker-compose.yml: services.notes-api.labels")
    edge(g, "acorn.web", "HostRegexp(`^.+\\.example\\.org$`)")


def test_traefik_disabled_internal_and_foreign_services():
    g, resolver, ch = world(TRAEFIK)
    collect_traefik(g, resolver, ch)
    assert not any(r["to"] in ("acorn.hidden", "acorn.dash", "acorn.other") for r in routes(g))
    assert drift(g, "unresolved_upstream") == [("acorn.traefik -> elsewhere@file", "docker-compose.yml: services.other.labels")]


def test_traefik_long_regexp_title_is_shortened():
    svc = {"traefik": {"image": "traefik:v3"}, "web": {"image": "w", "labels": [
        "traefik.http.routers.w.rule=HostRegexp(`" + "a" * 200 + "`)"]}}
    g, resolver, ch = world(svc)
    assert collect_traefik(g, resolver, ch) == 1
    title = routes(g)[0]["title"]
    assert len(title) <= 60 and title.endswith("…")


def test_traefik_router_without_rule_is_drift():
    svc = {"traefik": {"image": "traefik:v3"}, "web": {"image": "w", "labels": ["traefik.http.routers.w.service=x"]}}
    g, resolver, ch = world(svc)
    assert collect_traefik(g, resolver, ch) == 0 and drift(g, "unparsed_proxy_block")


def test_traefik_no_traefik_service_adds_nothing_and_records_drift():
    svc = {k: v for k, v in TRAEFIK.items() if k != "traefik"}
    g, resolver, ch = world(svc)
    assert collect_traefik(g, resolver, ch) == 0
    assert not routes(g) and "acorn.proxy" not in g.elements and drift(g, "unparsed_proxy_block")


def test_traefik_without_any_labels_is_silent():
    g, resolver, ch = world({"traefik": {"image": "traefik:v3"}, "web": {"image": "w"}})
    assert collect_traefik(g, resolver, ch) == 0 and not g.drift


@pytest.mark.parametrize("labels", [None, [], "nonsense", 5, [None, 3, "noequals"], {"a": None, "traefik.http.routers.x.rule": None}])
def test_traefik_odd_labels_never_raise(labels):
    g, resolver, ch = world({"traefik": {"image": "traefik:v3"}, "web": {"image": "w", "labels": labels}})
    assert collect_traefik(g, resolver, ch) == 0
