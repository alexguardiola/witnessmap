"""A config you did not write: it must not read outside the directory you allow, nor stall the run with nested aliases."""
import json
import shutil
import time
from pathlib import Path

import pytest
import yaml

from witnessmap.cli import EXIT_OK, EXIT_REJECTED, EXIT_USAGE, main
from witnessmap.config import ConfigError, load
from witnessmap.safeyaml import MAX_VALUES, YamlTooLargeError, load as load_yaml, load_all as load_all_yaml

EXAMPLE = Path(__file__).parent.parent / "examples" / "acorn-lab"
WORKFLOW = EXAMPLE / "n8n"


@pytest.fixture
def lab(tmp_path):
    root = tmp_path / "ws" / "acorn-lab"
    shutil.copytree(EXAMPLE, root, ignore=shutil.ignore_patterns("out", ".env"))
    return root


def run(lab, *extra):
    return main(["generate", "-c", str(lab / "witnessmap.yaml"), "-o", str(lab / "out"), *extra])


def edit(lab, old, new):
    cfg = lab / "witnessmap.yaml"
    text = cfg.read_text()
    assert old in text
    cfg.write_text(text.replace(old, new))


def outside_exports(lab) -> Path:
    """Copies of the workflow exports in a directory next to the workspace, where a confined run must not look."""
    outside = lab.parent.parent / "elsewhere"
    shutil.copytree(WORKFLOW, outside)
    shutil.rmtree(lab / "n8n")
    return outside


def refused(lab, capsys, source):
    assert run(lab, "--confine", str(lab)) == EXIT_REJECTED
    assert f"source {source} failed (PathOutsideRootError)" in capsys.readouterr().err
    assert not (lab / "out" / "model.json").exists()


def test_a_confined_run_reads_what_is_inside(lab):
    assert run(lab, "--confine", str(lab)) == EXIT_OK
    assert json.loads((lab / "out" / "model.json").read_text())["sources"]["n8n"]["ok"]


def test_a_confined_run_refuses_a_relative_glob_that_climbs_out(lab, capsys):
    outside_exports(lab)
    edit(lab, "exports: n8n/*.json", "exports: ../../elsewhere/*.json")
    refused(lab, capsys, "n8n")


def test_a_confined_run_refuses_an_absolute_glob_outside(lab, capsys):
    outside = outside_exports(lab)
    edit(lab, "exports: n8n/*.json", f"exports: {outside}/*.json")
    refused(lab, capsys, "n8n")


def test_a_confined_run_refuses_a_glob_outside_even_when_nothing_matches(lab, capsys):
    shutil.rmtree(lab / "n8n")
    edit(lab, "exports: n8n/*.json", "exports: ../../nowhere/*.json")
    refused(lab, capsys, "n8n")


def test_a_confined_run_refuses_a_single_file_outside(lab, capsys):
    moved = lab.parent.parent / "docker-compose.yml"
    shutil.move(lab / "docker-compose.yml", moved)
    edit(lab, "compose: docker-compose.yml", f"compose: {moved}")
    refused(lab, capsys, "compose:lab")


def test_a_confined_run_refuses_a_link_that_leads_outside(lab, capsys):
    outside = outside_exports(lab)
    (lab / "n8n").symlink_to(outside, target_is_directory=True)
    refused(lab, capsys, "n8n")


def test_a_confined_run_refuses_a_unit_file_that_is_a_link_outside(lab, capsys):
    timer = sorted((lab / "systemd").glob("*.timer"))[0]
    moved = lab.parent.parent / timer.name
    shutil.move(timer, moved)
    timer.symlink_to(moved)
    refused(lab, capsys, "systemd:lab")


def test_the_refusal_does_not_say_what_the_outside_file_holds(lab, capsys):
    secret = lab.parent.parent / "private.yml"
    secret.write_text("services:\n  hidden-service-name:\n    image: example/hidden:1\n")
    edit(lab, "compose: docker-compose.yml", "compose: ../../private.yml")
    assert run(lab, "--confine", str(lab)) == EXIT_REJECTED
    assert "hidden" not in capsys.readouterr().err
    assert "hidden" not in (lab / "out" / "rejected.json").read_text()


def test_a_confined_run_does_not_copy_a_spec_that_is_a_link_outside(lab, capsys):
    private = lab.parent.parent / "private.txt"
    private.write_text("specification {\n  element hiddenkind\n}\n")
    (lab / "spec.c4").unlink(missing_ok=True)
    (lab / "spec.c4").symlink_to(private)
    assert run(lab, "--confine", str(lab)) == EXIT_USAGE
    assert "outside the --confine directory" in capsys.readouterr().err
    assert not (lab / "out").exists()


@pytest.mark.parametrize("name", ["model.json", "rejected.json", "report.html", "likec4"])
def test_a_confined_run_does_not_write_through_a_link_in_the_output(lab, capsys, name):
    victim = lab.parent.parent / "victim"
    victim.mkdir()
    (victim / "spec.c4").write_text("untouched")
    (victim / "file").write_text("untouched")
    (lab / "out").mkdir()
    (lab / "out" / name).symlink_to(victim if name == "likec4" else victim / "file")
    assert run(lab, "--confine", str(lab)) == EXIT_USAGE
    assert f"out/{name}" in capsys.readouterr().err
    assert (victim / "file").read_text() == "untouched" and (victim / "spec.c4").read_text() == "untouched"


def test_a_confined_run_does_not_write_into_an_output_directory_that_is_a_link(lab, capsys):
    victim = lab.parent.parent / "victim"
    victim.mkdir()
    (lab / "build").symlink_to(victim, target_is_directory=True)
    assert main(["generate", "-c", str(lab / "witnessmap.yaml"), "-o", str(lab / "build" / "out"),
                 "--confine", str(lab)]) == EXIT_USAGE
    assert "build" in capsys.readouterr().err
    assert list(victim.iterdir()) == []


def test_a_confined_run_checks_the_output_path_before_dot_dot_is_collapsed(lab, capsys):
    victim = lab.parent.parent / "victim"
    (victim / "nested").mkdir(parents=True)
    (lab / "link").symlink_to(victim / "nested", target_is_directory=True)
    out = f"{lab}/link/../out"
    assert main(["generate", "-c", str(lab / "witnessmap.yaml"), "-o", out, "--confine", str(lab)]) == EXIT_USAGE
    assert "link" in capsys.readouterr().err
    assert list(victim.iterdir()) == [victim / "nested"]


def test_a_confined_run_checks_the_output_path_it_writes_to(lab, capsys, monkeypatch):
    victim = lab.parent.parent / "victim"
    victim.mkdir()
    (lab / "~").symlink_to(victim, target_is_directory=True)
    monkeypatch.chdir(lab)
    assert main(["generate", "-c", "witnessmap.yaml", "-o", "~/out", "--confine", str(lab)]) == EXIT_USAGE
    assert "~" in capsys.readouterr().err
    assert list(victim.iterdir()) == []


def confined_to(lab, out):
    return main(["generate", "-c", str(lab / "witnessmap.yaml"), "-o", str(out), "--confine", str(lab)])


def victim_file(lab) -> Path:
    victim = lab.parent.parent / "victim"
    victim.mkdir()
    (victim / "file").write_text("untouched")
    return victim / "file"


def test_a_confined_run_sees_a_link_after_a_missing_directory_and_dot_dot(lab, capsys):
    victim = lab.parent.parent / "victim"
    victim.mkdir()
    (lab / "out").symlink_to(victim, target_is_directory=True)
    assert confined_to(lab, f"{lab}/missing/../out") == EXIT_USAGE
    assert "out" in capsys.readouterr().err
    assert list(victim.iterdir()) == []


def test_a_confined_run_checks_inside_an_outside_link_that_points_back_in(lab, capsys, tmp_path):
    target = victim_file(lab)
    (lab / "out").mkdir()
    (lab / "out" / "model.json").symlink_to(target)
    (tmp_path / "outlink").symlink_to(lab / "out", target_is_directory=True)
    assert confined_to(lab, tmp_path / "outlink") == EXIT_USAGE
    assert "out/model.json" in capsys.readouterr().err
    assert target.read_text() == "untouched"


def test_a_confined_run_follows_a_chain_of_links_one_hop_at_a_time(lab, capsys, tmp_path):
    victim = lab.parent.parent / "victim"
    victim.mkdir()
    (lab / "hop").symlink_to(victim, target_is_directory=True)
    (tmp_path / "outlink").symlink_to(lab / "hop", target_is_directory=True)
    assert confined_to(lab, tmp_path / "outlink") == EXIT_USAGE
    assert "hop" in capsys.readouterr().err
    assert list(victim.iterdir()) == []


def test_a_confined_run_sees_a_link_in_an_output_path_spelled_with_a_double_slash(lab, capsys):
    target = victim_file(lab)
    (lab / "out").mkdir()
    (lab / "out" / "model.json").symlink_to(target)
    assert confined_to(lab, f"/{lab}/out") == EXIT_USAGE
    assert "out/model.json" in capsys.readouterr().err
    assert target.read_text() == "untouched"


def test_a_confined_run_fails_closed_on_an_output_directory_it_cannot_list(lab, capsys):
    target = victim_file(lab)
    (lab / "out").mkdir()
    (lab / "out" / "model.json").symlink_to(target)
    (lab / "out").chmod(0o300)
    try:
        assert run(lab, "--confine", str(lab)) == EXIT_USAGE
    finally:
        (lab / "out").chmod(0o700)
    assert "out" in capsys.readouterr().err
    assert target.read_text() == "untouched"


def test_a_confined_run_refuses_a_config_that_is_a_link_outside(lab, capsys):
    outside = lab.parent.parent / "elsewhere"
    shutil.copytree(lab, outside)
    (lab / "witnessmap.yaml").unlink()
    (lab / "witnessmap.yaml").symlink_to(outside / "witnessmap.yaml")
    assert run(lab, "--confine", str(lab)) == EXIT_USAGE
    assert "--confine" in capsys.readouterr().err
    assert not (lab / "out").exists()
    assert run(lab) == EXIT_OK


def test_a_confined_run_may_write_outside_when_the_command_line_says_so(lab, tmp_path):
    out = tmp_path / "elsewhere-out"
    assert main(["generate", "-c", str(lab / "witnessmap.yaml"), "-o", str(out), "--confine", str(lab)]) == EXIT_OK
    assert (out / "model.json").is_file()


def test_a_second_confined_run_over_its_own_output_works(lab):
    assert run(lab, "--confine", str(lab)) == EXIT_OK
    assert run(lab, "--confine", str(lab)) == EXIT_OK


def test_one_outside_path_fails_only_its_own_source(lab):
    edit(lab, "caddyfile: Caddyfile", "caddyfile: ../../Caddyfile")
    assert run(lab, "--confine", str(lab)) == EXIT_REJECTED
    sources = json.loads((lab / "out" / "rejected.json").read_text())["problems"]
    assert [p for p in sources if "failed" in p] == ["source caddy:lab failed (PathOutsideRootError)"]


@pytest.mark.parametrize("name", ["lab[1]", "lab*", "lab?"])
def test_a_config_directory_with_glob_characters_in_its_name_still_globs(tmp_path, name):
    root = tmp_path / name
    shutil.copytree(EXAMPLE, root, ignore=shutil.ignore_patterns("out", ".env"))
    expected = sorted((root / "n8n").glob("*.json"))
    assert expected and load(root / "witnessmap.yaml").glob("n8n/*.json") == expected
    assert load(root / "witnessmap.yaml", root).glob("n8n/*.json") == expected
    assert run(root, "--confine", str(root)) == EXIT_OK


def test_the_confine_directory_can_be_above_the_config(lab):
    outside = outside_exports(lab)
    edit(lab, "exports: n8n/*.json", f"exports: {outside}/*.json")
    assert run(lab, "--confine", str(lab.parent.parent)) == EXIT_OK


def test_confine_needs_a_directory_that_exists(lab, capsys):
    assert run(lab, "--confine", str(lab / "missing")) == EXIT_USAGE
    assert "--confine" in capsys.readouterr().err


def test_without_confine_a_glob_outside_is_still_read(lab):
    outside_exports(lab)
    edit(lab, "exports: n8n/*.json", "exports: ../../elsewhere/*.json")
    assert run(lab) == EXIT_OK


def bomb(levels: int = 12, width: int = 9) -> str:
    lines = ['a0: &a0 ["x", "x", "x", "x", "x", "x", "x", "x", "x"]']
    for i in range(1, levels):
        lines.append(f"a{i}: &a{i} [{', '.join([f'*a{i - 1}'] * width)}]")
    return "\n".join(lines) + "\n"


def quick(fn):
    started = time.monotonic()
    fn()
    assert time.monotonic() - started < 20


def test_nested_aliases_are_refused_before_anything_walks_them():
    def attempt():
        with pytest.raises(YamlTooLargeError):
            load_yaml(bomb())
    quick(attempt)
    assert issubclass(YamlTooLargeError, yaml.YAMLError)


def test_a_structure_that_contains_itself_is_refused():
    with pytest.raises(YamlTooLargeError):
        load_yaml("a: &a [1, *a]\n")


def test_a_list_of_many_aliases_to_itself_is_refused_without_queueing_them_all(monkeypatch):
    import tracemalloc

    from witnessmap import safeyaml
    monkeypatch.setattr(safeyaml, "MAX_VALUES", 2000)
    text = f"x: &x [{', '.join(['*x'] * 2000)}]\n"
    tracemalloc.start()
    try:
        with pytest.raises(YamlTooLargeError):
            load_yaml(text)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 4_000_000


def test_one_document_of_a_stream_can_be_the_large_one():
    with pytest.raises(YamlTooLargeError):
        load_all_yaml("kind: ConfigMap\n---\n" + bomb())


def test_anchors_and_merge_keys_still_load():
    doc = load_yaml("x-common: &common\n  restart: always\n  environment: {A: '1'}\n"
                    "services:\n  api:\n    <<: *common\n    image: example/api:1\n  web:\n    <<: *common\n    image: example/web:1\n")
    assert doc["services"]["web"]["restart"] == "always"
    assert load_all_yaml("a: 1\n---\nb: 2\n") == [{"a": 1}, {"b": 2}]
    assert load_yaml("") is None


def test_a_large_honest_file_loads():
    text = "items:\n" + "".join(f"  - {{name: item{i}, value: {i}}}\n" for i in range(20000))
    assert len(load_yaml(text)["items"]) == 20000
    assert MAX_VALUES >= 1_000_000


def test_a_config_with_nested_aliases_is_a_config_error(tmp_path):
    path = tmp_path / "witnessmap.yaml"
    path.write_text("project: p\n" + bomb())
    with pytest.raises(ConfigError, match="invalid YAML"):
        load(path)


def test_a_compose_file_with_nested_aliases_fails_that_source_only(lab, capsys):
    (lab / "docker-compose.yml").write_text(bomb() + "services:\n  api:\n    image: example/api:1\n    environment: *a11\n")
    quick(lambda: run(lab))
    assert "source compose:lab failed (YamlTooLargeError)" in capsys.readouterr().err


def test_a_kubernetes_manifest_with_nested_aliases_fails_that_source_only(lab, capsys):
    (lab / "k8s").mkdir()
    (lab / "k8s" / "all.yaml").write_text("apiVersion: v1\nkind: ConfigMap\nmetadata: {name: big}\ndata:\n"
                                         + "".join(f"  {line}\n" for line in bomb().splitlines()))
    (lab / "witnessmap.yaml").write_text((lab / "witnessmap.yaml").read_text() + "\nkubernetes:\n  manifests: k8s/*.yaml\n")
    quick(lambda: run(lab))
    assert "source kubernetes failed (YamlTooLargeError)" in capsys.readouterr().err


def test_the_value_limit_applies_to_each_document_of_a_stream(monkeypatch):
    from witnessmap import safeyaml

    monkeypatch.setattr(safeyaml, "MAX_VALUES", 10)
    assert len(load_all_yaml("a: [1, 2, 3]\n---\nb: [1, 2, 3]\n---\nc: [1, 2, 3]\n")) == 3
    with pytest.raises(YamlTooLargeError):
        load_all_yaml("a: [1, 2, 3]\n---\nb: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]\n")


def test_the_graph_index_keeps_the_old_semantics():
    from witnessmap.model import Graph

    g = Graph()
    first = g.rel("a", "b", "calls", "t", "s", verified="declared")
    again = g.rel("a", "b", "calls", "t", "s2", verified="config", evidence="e")
    assert again is first and first["verified"] == "config" and len(g.relations) == 1
    g.relations = []  # finalize replaces the list with the relations it keeps
    assert g.rel("a", "b", "calls", "t", "s") is not first and len(g.relations) == 1
    g.relations.append({"from": "x", "to": "y", "kind": "calls", "title": "t", "verified": "config"})
    assert g.rel("x", "y", "calls", "t", "s") is g.relations[-1] and len(g.relations) == 2
    g.note("k", "i", "d")
    g.note("k", "i", "d")
    assert len(g.drift) == 1
    g.drift[0]["accepted"] = "known"  # an accepted entry no longer equals a fresh one
    g.note("k", "i", "d")
    assert [d["accepted"] for d in g.drift] == ["known", None]
    g.blind("k", "i")
    g.blind("k", "i")
    assert len(g.blind_spots) == 1
