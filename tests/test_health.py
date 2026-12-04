"""Job health from saved run history, through `witnessmap generate` and model.json."""
import json
from datetime import datetime, timedelta, timezone

import yaml

from witnessmap.cli import EXIT_OK, EXIT_USAGE, main
from witnessmap.health import parse_duration

CRON = "0 3 * * * /opt/acorn/backup.sh\n*/15 * * * * /opt/acorn/ping.sh\n0 6 * * 1 /opt/acorn/report.sh\n0 1 * * * /opt/acorn/rotate.sh\n"
JOBS = {f"lab.jobs.{name}": {"touches": []} for name in ("backup", "ping", "report", "rotate")}
SECRET_URL = "https://hc.example.org/ping/0f0f0f0f-not-a-real-uuid"


def generate(tmp_path, health=None, files=None, jobs=None):
    cfg = {"project": "acorn", "hosts": {"lab": {"crontab": "crontab.txt"}}, "jobs": {**JOBS, **(jobs or {})},
           "accepted_drift": [{"kind": "job_code_not_found", "item": j, "reason": "test"} for j in JOBS]}
    if health is not None:
        cfg["health"] = health
    (tmp_path / "witnessmap.yaml").write_text(yaml.safe_dump(cfg))
    (tmp_path / "crontab.txt").write_text(CRON)
    for name, text in (files or {}).items():
        (tmp_path / name).write_text(text)
    code = main(["generate", "-c", str(tmp_path / "witnessmap.yaml"), "-o", str(tmp_path / "out")])
    path = tmp_path / "out" / "model.json"
    return code, json.loads(path.read_text()) if path.exists() else None


def job(model, name):
    return next(el for el in model["elements"] if el["id"] == f"lab.jobs.{name}")


def test_without_health_it_is_a_blind_spot_and_coverage_says_null(tmp_path):
    code, model = generate(tmp_path)
    assert code == EXIT_OK and model["coverage"]["health"] is None
    assert [b["kind"] for b in model["blind_spots"] if b["kind"] == "no_health_evidence"] == ["no_health_evidence"]
    assert "health" not in job(model, "backup")["metadata"]


def test_healthchecks_export_sets_state_tags_and_never_keeps_ping_urls(tmp_path):
    checks = {"checks": [
        {"name": "backup", "slug": "backup", "status": "up", "last_ping": "2026-12-04T03:00:07+00:00", "ping_url": SECRET_URL},
        {"name": "Ping the API", "slug": "ping-api", "status": "grace", "last_ping": "2026-12-04T08:00:00+00:00", "ping_url": SECRET_URL},
        {"name": "report", "slug": "report", "status": "down", "last_ping": None, "update_url": SECRET_URL},
        {"name": "somebody else", "slug": "other", "status": "up"},
        "junk",
    ]}
    code, model = generate(tmp_path, {"healthchecks": "checks.json", "names": {"ping-api": "lab.jobs.ping"}},
                           {"checks.json": json.dumps(checks)})
    assert code == EXIT_OK
    assert job(model, "backup")["metadata"]["health"] == "up" and job(model, "backup")["metadata"]["last_run"] == "2026-12-04T03:00:07+00:00"
    assert (job(model, "ping")["metadata"]["health"], job(model, "ping")["tags"]) == ("late", ["health_late"])
    assert (job(model, "report")["metadata"]["health"], job(model, "report")["tags"]) == ("down", ["health_down"])
    assert job(model, "rotate")["metadata"]["health"] == "unknown"
    assert model["coverage"]["health"] == {"up": 1, "late": 1, "down": 1, "never": 0, "unknown": 1}
    assert [d["item"] for d in model["drift"] if d["kind"] == "health_check_unmatched"] == ["other"]
    assert "hc.example.org" not in json.dumps(model) and "not-a-real-uuid" not in json.dumps(model)
    views = (tmp_path / "out" / "likec4" / "views.c4").read_text()
    assert "view health {" in views and "style element.tag = #health_down {" in views


def test_plain_runs_use_the_expected_cadence(tmp_path):
    now = datetime.now(timezone.utc)
    runs = [{"job": "lab.jobs.backup", "last_run": (now - timedelta(hours=30)).isoformat(), "ok": True},
            {"job": "ping", "last_run": (now - timedelta(minutes=5)).isoformat().replace("+00:00", "Z"), "ok": True},
            {"job": "report", "last_run": now.isoformat(), "ok": False},
            {"job": "rotate", "last_run": "not a date"}]
    code, model = generate(tmp_path, {"runs": "runs.json"}, {"runs.json": json.dumps(runs)},
                           jobs={"lab.jobs.backup": {"touches": [], "expect": "1d"}, "lab.jobs.ping": {"touches": [], "expect": "30m"}})
    assert code == EXIT_OK
    assert [job(model, n)["metadata"]["health"] for n in ("backup", "ping", "report", "rotate")] == ["late", "up", "down", "never"]


def test_a_broken_health_export_fails_its_source_without_crashing(tmp_path, capsys):
    code, model = generate(tmp_path, {"runs": "runs.json"}, {"runs.json": "{broken"})
    assert code == 3 and model is None and "source health:runs failed" in capsys.readouterr().err


def test_bad_expect_and_unknown_health_keys_are_config_errors(tmp_path, capsys):
    code, _ = generate(tmp_path, jobs={"lab.jobs.backup": {"touches": [], "expect": "daily"}})
    assert code == EXIT_USAGE and "jobs.lab.jobs.backup.expect" in capsys.readouterr().err
    code, _ = generate(tmp_path, {"healthcheck": "x"})
    assert code == EXIT_USAGE


def test_parse_duration():
    assert [parse_duration(x) for x in ("30m", " 6h ", "1d", "2w", "soon", None, "1.5d")] == [
        timedelta(minutes=30), timedelta(hours=6), timedelta(days=1), timedelta(weeks=2), None, None, None]
