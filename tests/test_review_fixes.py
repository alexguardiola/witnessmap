"""Regression tests for the findings of the independent review before v0.1.0."""
import json
import shutil
from pathlib import Path

import pytest

from witnessmap.cli import EXIT_OK, EXIT_REJECTED, EXIT_USAGE, main
from witnessmap.config import check
from witnessmap.emit import default_spec, spec_kinds
from witnessmap.model import Graph, finalize, ident, to_json, validate_model
from witnessmap.redact import redact
from witnessmap.resolve import Resolver

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "acorn-lab"


@pytest.fixture
def lab(tmp_path):
    root = tmp_path / "acorn-lab"
    shutil.copytree(EXAMPLE, root, ignore=shutil.ignore_patterns("out", ".env"))
    return root


@pytest.mark.parametrize("url", ["http://localhost:${PORT}/health", "http://h:80x/", "http://db:99999/", "http://[::1/"])
def test_a_url_with_a_bad_port_does_not_crash_the_resolver(url):
    element, hostport = Resolver().url(url)
    assert element is None


def test_a_bad_port_in_job_code_is_drift_not_a_crash(lab):
    script = lab / "scripts" / "backup.sh"
    script.write_text(script.read_text() + 'curl "http://localhost:${PORT}/health"\n')
    assert main(["generate", "-c", str(lab / "witnessmap.yaml"), "-o", str(lab / "out")]) == EXIT_OK


@pytest.mark.parametrize("line,secret", [
    ("curl -u admin:hunter2hunter2 http://db:5432/x", "hunter2hunter2"),
    ("curl --user admin:hunter2hunter2 http://db:5432/x", "hunter2hunter2"),
    ("requests.get('https://user:" + "pw123456" + "@api.example.test/v1')", "pw123456"),
    ("headers = {'Authorization': 'Token abcd1234efgh'}", "abcd1234efgh"),
    ('-H "Authorization: Digest qwerty99"', "qwerty99"),
    ('auth=("admin", "s3cretpass")', "s3cretpass"),
    ("DB_PASSWORD=opensesame42", "opensesame42"),
    ("export API_TOKEN=abc123def", "abc123def"),
])
def test_credentials_in_evidence_are_redacted(line, secret):
    assert secret not in redact(line)


@pytest.mark.parametrize("word", ["link", "view", "title", "style", "description", "include", "tag", "metadata"])
def test_likec4_keywords_never_become_bare_ids(word):
    assert ident(word) == f"{word}_"
    g = Graph()
    g.add("lab", "host", "Lab", "t")
    g.add(f"lab.{word}", "service", word, "t")
    finalize(g)
    errors = validate_model(to_json(g), *spec_kinds(default_spec()))
    assert any("reserved" in e for e in errors)


def test_a_job_called_link_generates_a_valid_id(lab):
    (lab / "scripts" / "link.sh").write_text("#!/bin/sh\necho hi\n")
    cron = lab / "crontab.txt"
    cron.write_text(cron.read_text() + "0 5 * * * /opt/acorn/scripts/link.sh\n")
    assert main(["generate", "-c", str(lab / "witnessmap.yaml"), "-o", str(lab / "out")]) == EXIT_OK
    ids = {e["id"] for e in json.loads((lab / "out" / "model.json").read_text())["elements"]}
    assert "lab.jobs.link_" in ids


def test_a_rejected_model_does_not_write_the_leaked_secret_anywhere(lab):
    secret = "Sup3rSecretValue-42xyz"
    cfg = lab / "witnessmap.yaml"
    cfg.write_text(cfg.read_text().replace("title: Reading feeds", f"title: Reading feeds {secret}"))
    (lab / ".env").write_text(f"API_PASSWORD={secret}\n")
    assert main(["generate", "-c", str(cfg), "-o", str(lab / "out"), "--secrets-file", str(lab / ".env")]) == EXIT_REJECTED
    for path in (lab / "out").rglob("*"):
        if path.is_file():
            assert secret not in path.read_text(errors="ignore"), path


@pytest.mark.parametrize("data,needle", [
    ({"project": "p", "externals": ["a"]}, "externals"),
    ({"project": "p", "jobs": ["a"]}, "jobs"),
    ({"project": "p", "jobs": {"a.jobs.b": "nope"}}, "jobs.a.jobs.b"),
    ({"project": "p", "hosts": ["a"]}, "hosts"),
    ({"project": "p", "hints": [3]}, "hints[0]"),
    ({"project": "p", "accepted_drift": [3]}, "accepted_drift[0]"),
    ({"project": "p", "invariants": [1]}, "invariants"),
    ({"project": "p", "invariants": {"min_counts": {"job": "x"}}}, "min_counts.job"),
])
def test_wrong_section_types_are_config_errors(data, needle):
    assert any(needle in e for e in check(data))


def test_a_missing_secrets_file_is_a_usage_error(lab, capsys):
    code = main(["generate", "-c", str(lab / "witnessmap.yaml"), "-o", str(lab / "out"), "--secrets-file", str(lab / "nope")])
    assert code == EXIT_USAGE
    assert "nope" in capsys.readouterr().err


def test_unicode_project_names_are_accepted():
    assert not any("project" in e for e in check({"project": "Café Lab"}))


def test_drift_strict_fails_when_drift_is_open(lab):
    main(["generate", "-c", str(lab / "witnessmap.yaml"), "-o", str(lab / "out")])
    assert main(["drift", "--strict", "-o", str(lab / "out")]) == 1


def test_a_stale_job_entry_is_reported_once(lab):
    cfg = lab / "witnessmap.yaml"
    cfg.write_text(cfg.read_text().replace("jobs:\n", "jobs:\n  lab.jobs.gone:\n    touches: []\n", 1))
    main(["generate", "-c", str(cfg), "-o", str(lab / "out")])
    drift = json.loads((lab / "out" / "model.json").read_text())["drift"]
    assert [d["kind"] for d in drift if "lab.jobs.gone" in d["item"]] == ["job_config_unmatched"]


def test_cd_to_a_parent_does_not_widen_what_the_verifier_reads(tmp_path):
    from witnessmap.model import Job
    from witnessmap.verify import job_files
    root = tmp_path / "code"
    (root / "scripts").mkdir(parents=True)
    (tmp_path / "outside.sh").write_text("curl http://secret-host:1/\n")
    job = Job("lab.jobs.x", "lab", "x", "cron", "* * * * *", ["cd .. && sh outside.sh"], True, str(root))
    assert all(str(p).startswith(str(root)) for p in job_files(job))
