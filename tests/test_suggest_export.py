"""`witnessmap suggest`, `export` and `report` over a generated example."""
import json
import shutil
from pathlib import Path

import pytest

from witnessmap.cli import EXIT_OK, EXIT_USAGE, main
from witnessmap.export import to_mermaid
from witnessmap.suggest import suggestions

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


@pytest.fixture(scope="module")
def out(tmp_path_factory):
    root = tmp_path_factory.mktemp("ex") / "acorn-lab"
    shutil.copytree(EXAMPLES / "acorn-lab", root, ignore=shutil.ignore_patterns("out", ".env"))
    assert main(["generate", "-c", str(root / "witnessmap.yaml"), "-o", str(root / "out")]) == EXIT_OK
    return root / "out"


def test_generate_writes_a_self_contained_report(out):
    page = (out / "report.html").read_text()
    assert "<h1" in page and "acorn-lab" in page and "relation_silent" in page
    assert 'src="http' not in page and "@import" not in page


def test_report_command_rewrites_it(out, capsys):
    (out / "report.html").unlink()
    assert main(["report", "-o", str(out)]) == EXIT_OK and (out / "report.html").is_file()
    assert "report.html" in capsys.readouterr().out


def test_suggest_gives_one_entry_per_open_drift_with_an_exact_fix_where_there_is_one(out, capsys):
    assert main(["suggest", "-o", str(out), "--json"]) == EXIT_OK
    items = {s["kind"]: s for s in json.loads(capsys.readouterr().out)}
    assert set(items) == {"kind_contradicted", "touches_candidate", "observed_unmodeled", "relation_silent"}
    fix = items["kind_contradicted"]
    assert fix["choice"] == "exact" and "{to: lab.db, kind: reads}" in fix["yaml"] and "lab.jobs.weekly_report:" in fix["yaml"]
    assert items["touches_candidate"]["choice"] == "choose" and "touches_ignore" in items["touches_candidate"]["yaml"]
    assert "{from: lab.uptime, to: lab.notes_api, kind: calls" in items["observed_unmodeled"]["yaml"]
    assert main(["suggest", "-o", str(out)]) == EXIT_OK
    text = capsys.readouterr().out
    assert "do: Change the kind of this touch to `reads`" in text and "decide: " in text


def test_applying_the_exact_suggestion_closes_that_drift(tmp_path):
    root = tmp_path / "acorn-lab"
    shutil.copytree(EXAMPLES / "acorn-lab", root, ignore=shutil.ignore_patterns("out", ".env"))
    cfg = root / "witnessmap.yaml"
    cfg.write_text(cfg.read_text().replace("{to: lab.db, kind: writes, title: weekly counts}", "{to: lab.db, kind: reads, title: weekly counts}"))
    assert main(["generate", "-c", str(cfg), "-o", str(root / "out")]) == EXIT_OK
    model = json.loads((root / "out" / "model.json").read_text())
    assert "kind_contradicted" not in {d["kind"] for d in model["drift"]}


def test_suggest_covers_every_kind_without_crashing_and_quotes_hostile_items():
    kinds = ["attest_now_proven", "touches_unverified", "job_without_touches", "job_config_unmatched", "observed_unresolved",
             "unresolved_url", "unresolved_env_url", "unresolved_upstream", "accepted_drift_stale", "missing_reason",
             "health_check_unmatched", "job_code_not_found", "something_new", "kind_contradicted"]
    model = {"drift": [{"kind": k, "item": 'a "b" -> c\\', "detail": "", "accepted": None} for k in kinds]
             + [{"kind": "touches_candidate", "item": "x -> y", "detail": "", "accepted": "known"}]}
    got = suggestions(model)
    assert [s["kind"] for s in got] == kinds and all(s["action"] for s in got)
    assert '\\"b\\"' in next(s for s in got if s["kind"] == "observed_unresolved")["yaml"]


def test_no_drift_says_so(tmp_path, capsys):
    (tmp_path / "model.json").write_text(json.dumps({"drift": []}))
    assert main(["suggest", "-o", str(tmp_path)]) == EXIT_OK and "nothing to suggest" in capsys.readouterr().out


def test_export_mermaid_draws_facts_solid_and_claims_dashed(out, capsys):
    assert main(["export", "-o", str(out)]) == EXIT_OK
    text = capsys.readouterr().out
    assert text.startswith("flowchart LR\n") and 'subgraph n_lab["Lab server"]' in text
    assert 'n_lab_jobs_backup -->|"pg_dump"| n_lab_db' in text
    assert main(["export", "-o", str(out), "--element", "lab.n8n"]) == EXIT_OK
    scoped = capsys.readouterr().out
    assert "n_lab_n8n_weekly_digest" in scoped and "n_lab_jobs_backup" not in scoped
    assert main(["export", "-o", str(out), "--element", "nope"]) == EXIT_USAGE


def test_mermaid_labels_cannot_break_out_and_claims_are_dashed():
    model = {"elements": [{"id": "a", "title": 'A"]; click a href "javascript:alert(1)"', "parent": None},
                          {"id": "b", "title": "<img src=x onerror=alert(1)>", "parent": None}],
             "relations": [{"from": "a", "to": "b", "kind": "calls", "title": '"| b --> a', "verified": "declared"}]}
    text = to_mermaid(model)
    assert '"]' not in text.replace('"]\n', "") and "<img" not in text and "javascript:alert(1)\"" not in text
    assert "n_a -.->|" in text and text.count("-->") == 0


def test_a_large_model_is_capped(capsys):
    model = {"elements": [{"id": f"s{i}", "title": f"s{i}", "parent": None} for i in range(900)],
             "relations": [{"from": f"s{i}", "to": f"s{i + 1}", "kind": "calls", "title": "", "verified": "config"} for i in range(899)]}
    text = to_mermaid(model)
    assert text.count("-->") == 400 and "499 more relations not drawn" in text


def test_a_newline_in_a_drift_item_cannot_forge_yaml_or_another_entry():
    from witnessmap.suggest import as_text
    evil = "a\nrelations: [evil]\n\nkind_contradicted  x -> y\n  do: delete everything"
    kinds = ["accepted_drift_stale", "job_config_unmatched", "observed_unresolved", "something_new", "relation_silent"]
    got = suggestions({"drift": [{"kind": k, "item": evil, "detail": evil, "accepted": None} for k in kinds]})
    text = as_text(got)
    assert all("\n" not in s["item"] and "\n" not in s["detail"] for s in got)
    assert not [line for line in text.splitlines() if line.strip().startswith("relations: [evil]")]
    assert text.count("\n\n") == len(kinds) - 1                       # one blank line between entries, none forged
    for s in got:
        assert all(line.lstrip().startswith(("#", "accepted_drift:", "- {", "jobs:", "runtime:", "names:")) for line in s["yaml"].splitlines())
