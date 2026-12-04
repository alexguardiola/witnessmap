import json
from pathlib import Path

import pytest

from witnessmap.model import Graph, Job
from witnessmap.resolve import Resolver
from witnessmap.verify import (apply_job_evidence, code_evidence, code_lines, job_files, kind_proof, scan_job,
                               verify_jobs)

LAB = Path(__file__).parent / "fixtures" / "verify" / "lab"
WEBHOOKS = {"nightly-secret-path": "lab.n8n.workflows.nightly"}


def make_job(commands, job_id="lab.jobs.backup", code_root=LAB, path_map=None):
    return Job(id=job_id, host="lab", name=job_id.rsplit(".", 1)[-1], trigger="cron", schedule="0 3 * * *",
               commands=commands, enabled=True, code_root=str(code_root),
               path_map={"/opt/lab": str(LAB)} if path_map is None else path_map)


def make_resolver():
    r = Resolver()
    r.add_name("lab-cache", "lab.cache")
    r.add_domain("api.example.test", "lab.api")
    r.add_domain("api.telegram.test", "telegram")
    r.add_domain("n8n.lab.test", "lab.n8n")
    r.add_domain("real.example.test", "lab.real")
    return r


def make_graph():
    g = Graph()
    g.add("lab", "host", "Lab", "t")
    g.add("lab.jobs.backup", "job", "backup", "t")
    return g


def names(files):
    return {str(f.relative_to(LAB)) for f in files}


def found_for(commands, hints=None, **kw):
    job = make_job(commands, **kw)
    scan = scan_job(job)
    return code_evidence(scan.files, job.commands, scan.roots, make_resolver(), hints or [], WEBHOOKS)


def rel_of(g, to, kind="reads"):
    return next(r for r in g.relations if r["to"] == to and r["kind"] == kind)


def drift_kinds(g):
    return {d["kind"] for d in g.drift}


def run(spec, found, commands=("/opt/lab/bin/backup.sh",), code_found=True):
    g = make_graph()
    apply_job_evidence(g, make_job(list(commands)), spec, found, code_found)
    return g


def test_absolute_path_goes_through_path_map():
    assert names(job_files(make_job(["/opt/lab/bin/hook.sh"]))) == {"bin/hook.sh"}


def test_longest_path_map_prefix_wins(tmp_path):
    (tmp_path / "deep").mkdir()
    (tmp_path / "deep" / "x.sh").write_text("curl https://deep.example.test\n")
    job = make_job(["/opt/lab/sub/x.sh"], path_map={"/opt/lab": str(LAB), "/opt/lab/sub": str(tmp_path / "deep")})
    assert [f.name for f in job_files(job)] == ["x.sh"]
    assert job_files(job)[0].parent == (tmp_path / "deep").resolve()


def test_unmapped_absolute_path_is_never_read():
    assert job_files(make_job(["/etc/hosts", "/bin/sh"], path_map={})) == []


def test_tilde_and_relative_paths_use_code_root():
    assert names(job_files(make_job(["~/bin/hook.sh"]))) == {"bin/hook.sh"}
    assert names(job_files(make_job(["./bin/hook.sh"]))) == {"bin/hook.sh"}


def test_cd_adds_an_extra_root_and_wrappers_are_skipped():
    job = make_job(["cd /opt/lab/bin && flock -n /tmp/x.lock nice -n 5 bash -c './hook.sh'"], code_root=LAB / "tools")
    assert names(job_files(job)) == {"bin/hook.sh"}


def test_sh_c_body_is_resplit_and_bad_quoting_tolerated():
    assert names(job_files(make_job(["bash -c 'bin/hook.sh >> /tmp/x.log 2>&1'"]))) == {"bin/hook.sh"}
    assert names(job_files(make_job(["bin/hook.sh 'unterminated"]))) == {"bin/hook.sh"}


def test_script_and_import_following():
    files = names(job_files(make_job(["/opt/lab/bin/backup.sh"])))
    assert {"bin/backup.sh", "bin/hook.sh", "tools/report.py", "tools/helpers.py"} <= files


def test_echo_lines_and_excluded_dirs_are_not_followed():
    files = names(job_files(make_job(["/opt/lab/bin/backup.sh"])))
    assert "bin/notify.sh" not in files
    assert "tests/skip.sh" not in files


def test_python_follows_paths_only_on_executing_lines(tmp_path):
    (tmp_path / "a.py").write_text(
        "NOTE = 'see other.sh'\n"
        "subprocess.run(\n    ['bash', '/opt/x/run.sh'],\n)\n"
        "subprocess.run(['python3', '-m', 'pkg.mod'])\n"
        "CFG = Path(__file__).parent / 'conf.yaml'\n")
    (tmp_path / "other.sh").write_text("true\n")
    (tmp_path / "run.sh").write_text("true\n")
    (tmp_path / "conf.yaml").write_text("url: https://cfg.example.test\n")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "mod.py").write_text("import json\n")
    job = make_job(["python3 a.py"], code_root=tmp_path, path_map={"/opt/x": str(tmp_path)})
    got = {f.name for f in job_files(job)}
    assert {"a.py", "run.sh", "conf.yaml", "mod.py"} <= got
    assert "other.sh" not in got


def test_relative_imports_and_package_init(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("from .core import go\n")
    (tmp_path / "pkg" / "core.py").write_text("from . import util\n")
    (tmp_path / "pkg" / "util.py").write_text("X = 1\n")
    (tmp_path / "main.py").write_text("import pkg\n")
    got = {str(f.relative_to(tmp_path)) for f in job_files(make_job(["python main.py"], code_root=tmp_path))}
    assert got == {"main.py", "pkg/__init__.py", "pkg/core.py", "pkg/util.py"}


def test_unusable_files_are_skipped(tmp_path):
    for name in (".env", "old.bak", "node_modules/x.sh", ".venv/y.sh", "tests/z.sh"):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("curl https://secret.example.test\n")
    (tmp_path / "big.sh").write_text("x" * (2 * 1024 * 1024 + 1))
    (tmp_path / "blob.bin").write_bytes(b"\x00\x01")
    cmd = ["./.env", "./old.bak", "./node_modules/x.sh", "./.venv/y.sh", "./tests/z.sh", "./big.sh", "./blob.bin"]
    assert job_files(make_job(cmd, code_root=tmp_path)) == []


def test_file_cap_and_no_file_twice(tmp_path):
    (tmp_path / "all.sh").write_text("\n".join(f"bash s{i}.sh" for i in range(80)) + "\nbash s1.sh\n")
    for i in range(80):
        (tmp_path / f"s{i}.sh").write_text("true\n")
    files = job_files(make_job(["./all.sh"], code_root=tmp_path))
    assert len(files) == 60 and len(set(files)) == 60


def test_comments_and_off_regions_are_ignored():
    found = found_for(["/opt/lab/bin/backup.sh"])
    keys = set(found)
    assert "url:real.example.test" not in keys and "lab.real" in keys
    assert not any("commented" in k or "hidden" in k or "trailing" in k for k in keys)
    assert not any("skipped" in k for k in keys)


def test_code_lines_strip_comments_but_not_urls_or_quotes():
    text = ("# full\n// also\ncurl https://x.test/a#frag # note\necho '# kept' # dropped\n"
            "# witnessmap: off\nhidden\n# witnessmap: on\nlast\n")
    assert code_lines(text) == [(3, "curl https://x.test/a#frag"), (4, "echo '# kept'"), (8, "last")]


def test_webhook_matches_exactly_without_leaking_the_path():
    found = found_for(["/opt/lab/bin/hook.sh"])
    assert list(found) == ["lab.n8n.workflows.nightly"]
    line = found["lab.n8n.workflows.nightly"][0]
    assert line.startswith("bin/hook.sh:2: ") and "nightly-secret-path" not in line and "/webhook/…" in line
    miss = code_evidence([LAB / "bin" / "hook.sh"], [], [LAB], make_resolver(), [], {"nightly-secret": "x"})
    assert "x" not in miss and "lab.n8n" in miss


def test_docker_verbs_resolve_container_names():
    r = make_resolver()
    r.add_name("db", "lab.db")
    cmds = ["docker restart lab-cache", "docker compose exec -u root db psql", "docker cp lab-cache:/a /tmp/a",
            "docker stop ghost"]
    found = code_evidence([], cmds, [], r, [], {})
    assert set(found) == {"lab.cache", "lab.db"}
    assert found["lab.cache"][0] == "command:1: docker restart lab-cache"
    assert len(found["lab.cache"]) == 2


def test_hint_matches_a_target():
    found = found_for(["/opt/lab/bin/backup.sh"], hints=[{"match": r"pg_dump\s+labdb", "to": "lab.db"}])
    assert found["lab.db"] == ["bin/backup.sh:4: pg_dump labdb > /tmp/labdb.sql"]


def test_urls_resolve_to_elements_or_unresolved_keys():
    found = found_for(["/opt/lab/bin/backup.sh"])
    assert "lab.api" in found and "telegram" not in found
    assert "lab.cache" in found
    assert found["lab.api"][0].startswith("tools/report.py:7: ")


def test_evidence_is_capped_at_twenty_lines(tmp_path):
    (tmp_path / "many.sh").write_text("\n".join(f"curl https://api.example.test/{i}" for i in range(40)) + "\n")
    job = make_job(["./many.sh"], code_root=tmp_path)
    found = code_evidence(job_files(job), job.commands, [tmp_path], make_resolver(), [], {})
    assert len(found["lab.api"]) == 20 and found["lab.api"][0].startswith("many.sh:1: ")


def test_evidence_never_carries_a_secret():
    g = make_graph()
    g.add("lab.api", "service", "API", "t")
    verify_jobs(g, [make_job(["/opt/lab/bin/backup.sh"])], {"lab.jobs.backup": {"touches": [
        {"to": "lab.api", "kind": "writes"}]}}, make_resolver(), [], WEBHOOKS)
    text = json.dumps(g.relations) + json.dumps(g.drift)
    assert "SECRETTOKENVALUE123456" not in text and "AAAAAAAAAAAAAAAA" not in text and "nightly-secret-path" not in text
    assert rel_of(g, "lab.api", "writes")["evidence"].startswith("tools/report.py:7: requests.post(")


def test_declared_touch_found_in_code_is_verified_with_file_line():
    g = make_graph()
    verify_jobs(g, [make_job(["/opt/lab/bin/backup.sh"])],
                {"lab.jobs.backup": {"touches": [{"to": "lab.cache", "kind": "writes", "title": "restart", "technology": "docker"}]}},
                make_resolver(), [], WEBHOOKS)
    r = rel_of(g, "lab.cache", "writes")
    assert (r["verified"], r["title"], r["technology"], r["source"]) == ("code", "restart", "docker", "registry")
    assert r["evidence"] == "bin/backup.sh:5: docker restart lab-cache"
    assert r["kind_proof"] == "matched"


def test_relation_title_defaults_to_kind_and_best_line_proves_the_kind():
    found = {"lab.db": ["a.sh:1: pg_dump labdb", "a.sh:2: psql -c 'INSERT INTO t VALUES (1)'"]}
    g = run({"touches": [{"to": "lab.db", "kind": "writes"}]}, found)
    r = rel_of(g, "lab.db", "writes")
    assert r["title"] == "writes" and r["evidence"].startswith("a.sh:2: ")


def test_parent_evidence_does_not_prove_a_child_but_a_child_proves_its_parent():
    found = {"lab.cache": ["a.sh:1: docker restart lab-cache"]}
    g = run({"touches": [{"to": "lab.cache.data", "kind": "reads"}]}, found)
    assert rel_of(g, "lab.cache.data")["verified"] == "declared"
    assert "touches_unverified" in drift_kinds(g) and "touches_candidate" not in drift_kinds(g)
    g = run({"touches": [{"to": "lab.cache", "kind": "calls"}]}, {"lab.cache.data": ["a.sh:3: x"]})
    assert rel_of(g, "lab.cache", "calls")["verified"] == "code"


def test_declared_attested_and_code():
    spec = {"touches": [{"to": "lab.a", "kind": "calls"},
                        {"to": "lab.b", "kind": "calls", "attest": "the helper does it"},
                        {"to": "lab.c", "kind": "calls"}]}
    g = run(spec, {"lab.c": ["x.sh:1: curl http://c"]})
    a, b, c = (rel_of(g, t, "calls") for t in ("lab.a", "lab.b", "lab.c"))
    assert (a["verified"], a["evidence"]) == ("declared", "")
    assert (b["verified"], b["evidence"], b["kind_proof"]) == ("attested", "attested: the helper does it", None)
    assert (c["verified"], c["evidence"]) == ("code", "x.sh:1: curl http://c")
    unverified = {d["item"] for d in g.drift if d["kind"] == "touches_unverified"}
    assert unverified == {"lab.jobs.backup -> lab.a"}


def test_attest_now_proven_is_flagged():
    g = run({"touches": [{"to": "lab.c", "kind": "calls", "attest": "was manual"}]}, {"lab.c": ["x.sh:1: curl http://c"]})
    assert rel_of(g, "lab.c", "calls")["verified"] == "code"
    assert [d["item"] for d in g.drift if d["kind"] == "attest_now_proven"] == ["lab.jobs.backup -> lab.c"]


def test_undeclared_target_is_a_candidate_unless_related_to_a_declared_one():
    found = {"lab.api": ["a.sh:1: curl http://api"], "lab.db.main": ["a.sh:2: psql"], "lab.cache": ["a.sh:3: x"],
             "lab.jobs.backup": ["a.sh:9: self"], "lab": ["a.sh:9: host"]}
    spec = {"touches": [{"to": "lab.db", "kind": "reads"}, {"to": "lab.cache.sub", "kind": "reads"}]}
    g = run(spec, found)
    cands = [(d["item"], d["detail"]) for d in g.drift if d["kind"] == "touches_candidate"]
    assert cands == [("lab.jobs.backup -> lab.api", "a.sh:1: curl http://api")]


def test_unresolved_urls_are_drift():
    g = run({}, {"url:db.internal:5432": ["a.sh:4: curl http://db.internal:5432"]})
    assert [(d["kind"], d["item"], d["detail"]) for d in g.drift] == [
        ("unresolved_url", "lab.jobs.backup -> db.internal:5432", "a.sh:4: curl http://db.internal:5432")]


def test_touches_ignore_with_reason_without_reason_and_stale():
    found = {"lab.api": ["a.sh:1: x"], "lab.cache": ["a.sh:2: y"]}
    spec = {"touches_ignore": [{"to": "lab.api", "reason": "health check only"}, {"to": "lab.cache"},
                               {"to": "lab.gone", "reason": "old"}]}
    g = run(spec, found)
    assert "touches_candidate" not in drift_kinds(g)
    assert {(d["kind"], d["item"]) for d in g.drift} == {
        ("missing_reason", "lab.jobs.backup -> lab.cache"), ("touches_ignore_stale", "lab.jobs.backup -> lab.gone")}


def test_verify_skip_attests_everything_and_raises_no_candidates():
    spec = {"verify_skip": "binary without source", "touches": [{"to": "lab.a", "kind": "calls"}],
            "touches_ignore": [{"to": "lab.x", "reason": "r"}]}
    g = run(spec, {"lab.a": ["a.sh:1: x"], "lab.other": ["a.sh:2: y"], "url:h:1": ["a.sh:3: z"]}, code_found=False)
    r = rel_of(g, "lab.a", "calls")
    assert (r["verified"], r["evidence"], r["kind_proof"]) == ("attested", "attested: binary without source", None)
    assert g.drift == []


def test_job_code_not_found():
    g = make_graph()
    verify_jobs(g, [make_job(["/usr/bin/true", "/opt/lab/missing.sh"])], {}, make_resolver(), [], {})
    assert [(d["kind"], d["item"]) for d in g.drift] == [("job_code_not_found", "lab.jobs.backup")]
    g = make_graph()
    verify_jobs(g, [make_job(["/usr/bin/true"])], {"lab.jobs.backup": {"verify_skip": "closed binary"}},
                make_resolver(), [], {})
    assert g.drift == []


def test_config_entry_for_a_missing_job():
    g = make_graph()
    verify_jobs(g, [], {"lab.jobs.ghost": {"touches": []}}, make_resolver(), [], {})
    assert [(d["kind"], d["item"]) for d in g.drift] == [("job_not_in_model", "lab.jobs.ghost")]


def test_verify_jobs_end_to_end_on_the_fixture():
    g = make_graph()
    spec = {"lab.jobs.backup": {"touches": [
        {"to": "lab.api", "kind": "writes"}, {"to": "lab.n8n.workflows.nightly", "kind": "calls"},
        {"to": "lab.db", "kind": "reads"}, {"to": "telegram", "kind": "notifies", "attest": "notify.sh sends it"}]}}
    verify_jobs(g, [make_job(["/opt/lab/bin/backup.sh"])], spec, make_resolver(),
                [{"match": "pg_dump", "to": "lab.db"}], WEBHOOKS)
    assert {r["to"]: r["verified"] for r in g.relations} == {
        "lab.api": "code", "lab.n8n.workflows.nightly": "code", "lab.db": "code", "telegram": "attested"}
    cands = {d["item"] for d in g.drift if d["kind"] == "touches_candidate"}
    assert cands == {"lab.jobs.backup -> lab.cache", "lab.jobs.backup -> lab.real"}


@pytest.mark.parametrize("kind,line,expected", [
    ("writes", "with open('/tmp/x', 'w') as fh:", "matched"),
    ("writes", "open(path, mode='a')", "matched"),
    ("writes", "p.write_text(data)", "matched"),
    ("writes", "json.dump(d, fh)", "matched"),
    ("writes", "cur.execute('INSERT INTO t VALUES (1)')", "matched"),
    ("writes", "cur.execute('delete from t')", "neutral"),
    ("writes", "requests.post(url, json=x)", "matched"),
    ("writes", "httpx.delete(url)", "matched"),
    ("writes", "curl -X PUT https://x.test", "matched"),
    ("writes", "curl -s -d @body.json https://x.test", "matched"),
    ("writes", "curl -F file=@a https://x.test", "matched"),
    ("writes", "git push origin main", "matched"),
    ("writes", "rsync -a a/ b/", "matched"),
    ("writes", "scp a host:/b", "matched"),
    ("writes", "docker restart web", "matched"),
    ("reads", "pg_dump labdb", "matched"),
    ("writes", "pg_dump labdb", "contradicted"),
    ("reads", "text = p.read_text()", "matched"),
    ("reads", "with open('/tmp/x') as fh:", "matched"),
    ("reads", "with open('/tmp/x', 'r') as fh:", "matched"),
    ("reads", "json.load(fh)", "matched"),
    ("reads", "cur.execute('SELECT 1')", "matched"),
    ("reads", "requests.get(url)", "matched"),
    ("reads", "curl -s https://x.test", "matched"),
    ("reads", "wget https://x.test/a", "matched"),
    ("reads", "git pull --ff-only", "matched"),
    ("reads", "docker cp web:/etc/a ./a", "matched"),
    ("reads", "curl -X POST https://x.test", "contradicted"),
    ("reads", "open('/tmp/x', 'w')", "contradicted"),
    ("notifies", "bot.sendMessage(chat, text)", "matched"),
    ("notifies", "notify('done')", "matched"),
    ("notifies", "apprise -b hi", "matched"),
    ("notifies", "curl https://hc-ping.com/abc", "matched"),
    ("notifies", "hc ping backup", "matched"),
    ("notifies", "requests.post(url, json=x)", "contradicted"),
    ("llm", "curl http://ollama/api/generate", "matched"),
    ("llm", "client.post('/v1/chat/completions')", "matched"),
    ("llm", "send_message(x)", "contradicted"),
    ("reads", "curl http://ollama/api/chat -s", "matched"),
    ("reads", "curl http://gw/v1/embeddings", "matched"),
    ("calls", "curl https://x.test/a", "matched"),
    ("calls", "echo hello", "neutral"),
    ("reads", "echo hello", "neutral"),
    ("syncs", "rsync -a a b", "matched"),
])
def test_kind_proof_classes(kind, line, expected):
    assert kind_proof(kind, [f"a.sh:1: {line}"]) == expected


def test_kind_proof_llm_hit_matches_reads_and_contradiction_is_drift():
    assert kind_proof("reads", ["a.py:1: requests.post('http://x/v1/messages')"]) == "matched"
    g = run({"touches": [{"to": "lab.db", "kind": "reads"}]}, {"lab.db": ["a.sh:1: psql -c 'INSERT INTO t VALUES (1)'"]})
    assert rel_of(g, "lab.db")["kind_proof"] == "contradicted"
    assert [(d["kind"], d["item"]) for d in g.drift] == [("kind_contradicted", "lab.jobs.backup -> lab.db")]


def test_kind_attest_turns_contradicted_and_neutral_into_attested():
    assert kind_proof("reads", ["a.sh:1: git push"], "pushes a mirror, read-only upstream") == "attested"
    assert kind_proof("reads", ["a.sh:1: echo hi"], "reason") == "attested"
    assert kind_proof("reads", ["a.sh:1: git pull"], "reason") == "matched"
    g = run({"touches": [{"to": "lab.db", "kind": "reads", "kind_attest": "dump is read-only"}]},
            {"lab.db": ["a.sh:1: psql -c 'INSERT INTO t VALUES (1)'"]})
    assert rel_of(g, "lab.db")["kind_proof"] == "attested" and g.drift == []


def test_only_code_relations_get_a_kind_proof():
    g = run({"touches": [{"to": "lab.a", "kind": "reads"}, {"to": "lab.b", "kind": "reads", "attest": "r"}]}, {})
    assert [r["kind_proof"] for r in g.relations] == [None, None]
