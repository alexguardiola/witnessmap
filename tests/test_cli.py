import json
import shutil
from pathlib import Path

import pytest

from witnessmap.cli import EXIT_OK, EXIT_REJECTED, EXIT_SOURCE, EXIT_STRICT, EXIT_USAGE, main

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "acorn-lab"


@pytest.fixture
def lab(tmp_path):
    root = tmp_path / "acorn-lab"
    shutil.copytree(EXAMPLE, root, ignore=shutil.ignore_patterns("out", ".env"))
    return root


def run(lab, *args):
    return main([*args[:1], "-c", str(lab / "witnessmap.yaml"), "-o", str(lab / "out"), *args[1:]])


def test_example_generates_a_valid_map_with_the_seeded_mistakes(lab, capsys):
    assert run(lab, "generate") == EXIT_OK
    model = json.loads((lab / "out" / "model.json").read_text())
    open_drift = {(d["kind"], d["item"]) for d in model["drift"] if not d["accepted"]}
    assert open_drift == {("kind_contradicted", "lab.jobs.weekly_report -> lab.db"),
                          ("touches_candidate", "lab.jobs.weekly_report -> lab.n8n.weekly_digest")}
    for name in ("spec.c4", "tags.c4", "model.c4", "views.c4", "likec4.config.json"):
        assert (lab / "out" / "likec4" / name).is_file()
    assert "2 open drift" in capsys.readouterr().out


def test_strict_fails_on_open_drift(lab):
    assert run(lab, "generate", "--strict") == EXIT_STRICT


def test_secret_gate_blocks_a_secret_in_a_title(lab, capsys):
    secret = "Sup3rSecretValue-42xyz"
    cfg = lab / "witnessmap.yaml"
    cfg.write_text(cfg.read_text().replace("title: Reading feeds", f"title: Reading feeds {secret}"))
    (lab / ".env").write_text(f"API_PASSWORD={secret}\n")
    code = main(["generate", "-c", str(cfg), "-o", str(lab / "out"), "--secrets-file", str(lab / ".env")])
    assert code == EXIT_REJECTED
    assert not (lab / "out" / "model.json").exists()
    assert secret not in capsys.readouterr().err


def test_a_failed_invariant_rejects_the_model(lab, capsys):
    cfg = lab / "witnessmap.yaml"
    cfg.write_text(cfg.read_text().replace("min_counts: {job: 3,", "min_counts: {job: 9,"))
    assert run(lab, "generate") == EXIT_REJECTED
    assert "job" in capsys.readouterr().err


def test_a_broken_source_rejects_the_model_and_keeps_the_published_one(lab, capsys):
    assert run(lab, "generate") == EXIT_OK
    published = (lab / "out" / "model.json").read_text()
    (lab / "n8n" / "weekly-digest.json").write_text("{not json")
    assert run(lab, "generate") == EXIT_REJECTED
    assert "n8n" in capsys.readouterr().err
    assert (lab / "out" / "model.json").read_text() == published


def test_a_broken_source_allowed_by_the_invariants_publishes_and_exits_2(lab):
    (lab / "n8n" / "weekly-digest.json").write_text("{not json")
    cfg = lab / "witnessmap.yaml"
    cfg.write_text(cfg.read_text().replace("min_counts: {job: 3, workflow: 3, elements: 15}", "min_counts: {job: 3}\n  sources_nonempty: false"))
    assert run(lab, "generate") == EXIT_SOURCE
    model = json.loads((lab / "out" / "model.json").read_text())
    assert model["sources"]["n8n"]["ok"] is False


def test_drift_and_explain(lab, capsys):
    run(lab, "generate")
    capsys.readouterr()
    assert main(["drift", "-o", str(lab / "out")]) == EXIT_OK
    out = capsys.readouterr().out
    assert "kind_contradicted" in out and "WEBHOOK_URL" not in out
    assert main(["drift", "--all", "-o", str(lab / "out")]) == EXIT_OK
    assert "accepted: n8n's own public address" in capsys.readouterr().out
    assert main(["explain", "lab.jobs.backup", "-o", str(lab / "out")]) == EXIT_OK
    out = capsys.readouterr().out
    assert "scripts/backup.sh:5:" in out and "kind:matched" in out
    assert main(["explain", "lab.nope", "-o", str(lab / "out")]) == EXIT_USAGE


def test_init_refuses_to_overwrite(tmp_path):
    assert main(["init", str(tmp_path)]) == EXIT_OK
    assert (tmp_path / "witnessmap.yaml").is_file() and (tmp_path / "spec.c4").is_file()
    assert main(["init", str(tmp_path)]) == EXIT_USAGE


def test_missing_config_is_a_usage_error(tmp_path, capsys):
    assert main(["generate", "-c", str(tmp_path / "nope.yaml"), "-o", str(tmp_path / "out")]) == EXIT_USAGE
    assert "witnessmap init" in capsys.readouterr().err


def test_example_co_maps_a_power_platform_tenant_with_no_open_drift(tmp_path, capsys):
    example = EXAMPLE.parent / "example-co"
    assert main(["generate", "-c", str(example / "witnessmap.yaml"), "-o", str(tmp_path / "out")]) == EXIT_OK
    model = json.loads((tmp_path / "out" / "model.json").read_text())
    assert [d for d in model["drift"] if not d["accepted"]] == []
    flows = [e for e in model["elements"] if e["kind"] == "workflow"]
    assert len(flows) == 6
    assert any(r["to"].endswith("connectors.sharepointonline") and r["kind"] == "writes" for r in model["relations"])
