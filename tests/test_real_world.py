"""Defects found on the first run against a real system: each test pins one of them."""
import shutil
from pathlib import Path

import pytest

from witnessmap.cli import EXIT_REJECTED, main
from witnessmap.collectors import collect_all
from witnessmap.collectors.jobs import job_name
from witnessmap.config import load
from witnessmap.coverage import compute
from witnessmap.model import finalize
from witnessmap.verify import verify_jobs

EXAMPLE = Path(__file__).parent.parent / "examples" / "acorn-lab"


@pytest.mark.parametrize("command,name", [
    ("/opt/lab/bin/run-checked nightly-dump -- /opt/lab/bin/dump-db --all", "dump-db"),
    ("/opt/lab/bin/run-checked weekly -- python3 -m tools.report", "report"),
    ("cd /opt/lab && ./bin/run-checked index -- ./bin/reindex > /tmp/index.log 2>&1", "reindex"),
    ("nice -n 10 /usr/local/bin/rotate-logs", "rotate-logs"),
    ("timeout 300 bash /opt/lab/bin/sync-media", "sync-media"),
    ("/usr/bin/rsync -a -- /data /backup", "rsync"),
    ("timeout -s KILL 10 /usr/bin/prune-cache", "prune-cache"),
    ("timeout -s KILL 10 prune-cache", "prune-cache"),
    ("bash -c 'cd /opt/lab && ./bin/rebuild-index --fast'", "rebuild-index"),
    ("/bin/sh -c \"/opt/lab/bin/rotate\"", "rotate"),
    ("/opt/lab/bin/run-checked label -- \"\"", "run-checked"),
    ("timeout", "timeout"),
    ("nice", "nice"),
    ("/opt/lab/bin/run-checked -- --", "run-checked"),
])
def test_a_wrapped_command_is_named_after_what_it_runs(command, name):
    assert job_name(command) == name


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def project(tmp_path, config: str, files: dict[str, str]):
    root = tmp_path / "proj"
    for name, text in files.items():
        write(root / name, text)
    cfg = load(write(root / "witnessmap.yaml", config))
    collected = collect_all(cfg)
    g = collected.graph
    verify_jobs(g, collected.jobs, cfg.section("jobs", {}), collected.resolver, cfg.section("hints", []),
                collected.webhooks)
    finalize(g, cfg.section("accepted_drift", []))
    compute(cfg, g, None, None)
    return g


COMPOSE = """services:
  api:
    image: example/api:1
    environment:
      - CACHE_URL=http://cache:6379
  cache:
    image: redis:7
"""
CONFIG = """project: wrapped
hosts:
  lab:
    compose: docker-compose.yml
    crontab: crontab.txt
    code_root: .
    path_map: {/opt/lab: .}
"""


def drift(g, kind):
    return [d["item"] for d in g.drift if d["kind"] == kind]


def test_a_source_file_a_job_names_is_not_read_as_that_jobs_code(tmp_path):
    """A deploy script that names the Compose file does not call what the Compose environment names."""
    g = project(tmp_path, CONFIG, {
        "docker-compose.yml": COMPOSE,
        "crontab.txt": "0 4 * * * /opt/lab/deploy.sh\n",
        "deploy.sh": "#!/bin/sh\ndocker compose -f /opt/lab/docker-compose.yml pull\n",
    })
    assert drift(g, "touches_candidate") == []
    assert drift(g, "unresolved_url") == []


def test_a_jobs_own_config_file_is_still_read(tmp_path):
    g = project(tmp_path, CONFIG, {
        "docker-compose.yml": COMPOSE,
        "crontab.txt": "0 4 * * * /opt/lab/warm.sh\n",
        "warm.sh": "#!/bin/sh\n./warm --config /opt/lab/warm.yaml\n",
        "warm.yaml": "target: http://cache:6379\n",
    })
    assert drift(g, "touches_candidate") == ["lab.jobs.warm -> lab.cache"]


def test_prose_in_a_config_file_is_not_a_call(tmp_path):
    """A URL inside a description says what something is about; only a setting says what the job calls."""
    g = project(tmp_path, CONFIG, {
        "docker-compose.yml": COMPOSE,
        "crontab.txt": "0 4 * * * /opt/lab/catalog.sh\n",
        "catalog.sh": "#!/bin/sh\n./catalog --file /opt/lab/catalog.yaml\n",
        "catalog.yaml": ("entries:\n  - name: warm\n    description: Warms http://cache:6379 and reads https://docs.example.test/guide\n"
                         "    title: see https://wiki.example.test\n    endpoint: http://api:8080\n"),
    })
    assert drift(g, "touches_candidate") == ["lab.jobs.catalog -> lab.api"]
    assert drift(g, "unresolved_url") == []


@pytest.fixture
def lab(tmp_path):
    root = tmp_path / "acorn-lab"
    shutil.copytree(EXAMPLE, root, ignore=shutil.ignore_patterns("out", ".env"))
    return root


def run(lab, *args):
    return main([*args[:1], "-c", str(lab / "witnessmap.yaml"), "-o", str(lab / "out"), *args[1:]])


def test_a_failed_source_names_the_error_class_and_never_its_text(lab, capsys):
    (lab / "n8n" / "weekly-digest.json").write_text("{not json")
    assert run(lab, "generate") == EXIT_REJECTED
    err = capsys.readouterr().err
    assert "source n8n failed (ValueError)" in err
    assert "not json" not in err  # the class only: the message may quote the file


def test_an_absolute_glob_reads_the_files_it_names(lab):
    cfg = lab / "witnessmap.yaml"
    text = cfg.read_text()
    assert "exports: n8n/*.json" in text
    cfg.write_text(text.replace("exports: n8n/*.json", f"exports: {lab}/n8n/*.json"))
    relative = load(cfg).glob("n8n/*.json")
    assert relative and load(cfg).glob(f"{lab}/n8n/*.json") == relative
    assert run(lab, "generate") != EXIT_REJECTED


PROXY_COMPOSE = """services:
  edge:
    image: caddy:2
  docs:
    image: nginx:1.27
  static:
    image: nginx:1.27
"""


def proxy_project(tmp_path, proxy_line: str):
    return project(tmp_path, f"project: edge\nhosts:\n  lab:\n    compose: docker-compose.yml\n{proxy_line}",
                   {"docker-compose.yml": PROXY_COMPOSE})


def test_naming_the_proxy_makes_the_other_web_servers_plain_services(tmp_path):
    g = proxy_project(tmp_path, "    proxy: edge\n")
    assert {e: g.elements[e]["kind"] for e in ("lab.edge", "lab.docs", "lab.static")} == {
        "lab.edge": "proxy", "lab.docs": "service", "lab.static": "service"}
    assert [b["item"] for b in g.blind_spots if b["kind"] == "proxy_routes_unread"] == ["lab.edge"]


def test_without_a_named_proxy_every_web_server_image_stays_a_proxy(tmp_path):
    g = proxy_project(tmp_path, "")
    assert {g.elements[e]["kind"] for e in ("lab.edge", "lab.docs", "lab.static")} == {"proxy"}
    spots = [b for b in g.blind_spots if b["kind"] == "proxy_routes_unread"]
    assert len(spots) == 3 and all("proxy:" in b["detail"] for b in spots)


def test_the_source_file_list_is_computed_once_per_config(tmp_path, monkeypatch):
    cfg = load(write(tmp_path / "witnessmap.yaml", "project: once\nn8n: {service: lab.n8n, exports: 'n8n/*.json'}\n"))
    calls = []
    real = type(cfg).glob
    monkeypatch.setattr(type(cfg), "glob", lambda self, pattern: calls.append(pattern) or real(self, pattern))
    assert cfg.source_files == cfg.source_files
    assert calls == ["n8n/*.json"]
