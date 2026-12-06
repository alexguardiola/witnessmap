"""witnessmap: build a C4 map of your services and automations where every arrow says how it is known."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import __version__
from .config import ConfigError, load
from .emit import default_spec, spec_kinds, write_workspace
from .model import FACTS, TRUST, finalize, open_drift, to_json, validate_model
from .redact import leaked

LIKEC4_IMAGE = "likec4/likec4:1.61.1@sha256:46331bc9925a48fea4e5c1cbe32cd92954038463868637dee6497b706e0960b5"
EXIT_OK, EXIT_STRICT, EXIT_SOURCE, EXIT_REJECTED, EXIT_USAGE = 0, 1, 2, 3, 64

INIT_CONFIG = """\
# Witnessmap config. Every path is relative to this file. Run `witnessmap generate` after editing.
project: my-lab
hosts:
  server:
    title: My server
    compose: docker-compose.yml
    # crontab: crontab.txt          # output of `crontab -l`
    # systemd: systemd/             # copies of your .timer and .service units
    # path_map: {/opt/app: .}       # absolute paths in job commands -> local copy of that code
externals: {}
jobs: {}
invariants:
  min_counts: {elements: 1}
"""


def _read_secrets(path: str | None) -> list[str]:
    """Values from a KEY=value file, used only to check that none of them reached the model."""
    if not path:
        return []
    values = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            value = line.split("=", 1)[1].strip().strip("'\"")
            if len(value) >= 12 and not value.startswith(("http://", "https://")):
                values.append(value)
    return values


def generate(args) -> int:
    from . import coverage, health, runtime
    from .collectors import collect_all
    from .invariants import check_invariants
    from .verify import verify_jobs

    cfg = load(args.config, args.confine)
    cfg.check_output(args.out)
    out = Path(args.out).resolve()
    spec_path = cfg.root / "spec.c4"
    spec = cfg.inside(spec_path).read_text(encoding="utf-8") if spec_path.exists() else default_spec()

    collected = collect_all(cfg)
    g = collected.graph
    verify_jobs(g, collected.jobs, cfg.section("jobs", {}), collected.resolver, cfg.section("hints", []), collected.webhooks)
    seen = runtime.collect(cfg, g, collected.resolver)
    job_health = health.collect(cfg, g)
    finalize(g, cfg.section("accepted_drift", []))
    coverage.compute(cfg, g, seen, job_health)
    model = to_json(g)

    previous_path = out / "model.json"
    previous = None
    if previous_path.exists():
        try:
            previous = json.loads(previous_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            print("warning: the previous model.json is unreadable; the drop check is skipped", file=sys.stderr)

    problems = validate_model(model, *spec_kinds(spec))
    problems += check_invariants(model, cfg.section("invariants", {}), previous)
    secrets = _read_secrets(args.secrets_file)
    text = json.dumps(model, ensure_ascii=False)
    problems += [f"value #{i + 1} of {args.secrets_file} (counting only values of 12+ characters that are not URLs) appears in the model"
                 for i in leaked(text, secrets)]

    out.mkdir(parents=True, exist_ok=True)
    if problems:
        # Only the reasons: the rejected model itself may hold the very secret that got it rejected.
        report = {"generated": model["generated"], "problems": problems}
        (out / "rejected.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        kept = "the published map is unchanged" if previous_path.exists() else "nothing was published"
        print(f"model rejected; {kept}:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return EXIT_REJECTED
    (out / "rejected.json").unlink(missing_ok=True)
    previous_path.write_text(json.dumps(model, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    write_workspace(model, out / "likec4", spec, cfg.project)
    _write_report(out, model, cfg.project)
    _summary(model)
    failed = [name for name, s in model["sources"].items() if not s.get("ok")]
    if failed:
        print(f"failed sources: {', '.join(failed)}", file=sys.stderr)
        return EXIT_SOURCE
    if args.strict and open_drift(model):
        return EXIT_STRICT
    return EXIT_OK


def _write_report(out: Path, model: dict, project: str) -> None:
    """report.html next to model.json; it links to the LikeC4 site only when one has been built."""
    from .report import render

    href = "site/index.html" if (out / "site" / "index.html").is_file() else None
    (out / "report.html").write_text(render(model, project, href), encoding="utf-8")


def _project(out: Path) -> str:
    try:
        return json.loads((out / "likec4" / "likec4.config.json").read_text(encoding="utf-8"))["name"]
    except (OSError, ValueError, KeyError):
        return "Witnessmap"


def report(args) -> int:
    out = Path(args.out)
    model = _load_model(args.out)
    _write_report(out, model, _project(out))
    print(f"report in {out / 'report.html'} (one self-contained file: open it or attach it)")
    return EXIT_OK


def suggest(args) -> int:
    from .suggest import as_text, suggestions

    items = suggestions(_load_model(args.out))
    print(json.dumps(items, indent=2, ensure_ascii=False) if args.json else as_text(items), end="" if not args.json else "\n")
    return EXIT_OK


def export(args) -> int:
    from .export import to_mermaid

    model = _load_model(args.out)
    if args.element and args.element not in {el["id"] for el in model["elements"]}:
        print(f"no element {args.element!r}", file=sys.stderr)
        return EXIT_USAGE
    print(to_mermaid(model, args.element), end="")
    return EXIT_OK


def _summary(model: dict) -> None:
    rels = model["relations"]
    by_trust = {level: sum(1 for r in rels if r["verified"] == level) for level in TRUST}
    facts = sum(by_trust[level] for level in FACTS)
    observed = f" + {by_trust['observed']} observed at runtime" if by_trust["observed"] else ""
    print(f"{len(model['elements'])} elements, {len(rels)} relations "
          f"({facts} facts: {by_trust['config']} config + {by_trust['code']} seen in code{observed}; "
          f"{by_trust['attested']} attested, {by_trust['declared']} declared only)")
    drift = open_drift(model)
    print(f"{len(drift)} open drift" + (" (run `witnessmap drift`)" if drift else ""))
    print(_runtime_line(model["coverage"].get("runtime")))
    spots = len(model["blind_spots"])
    print(f"{spots} blind spot{'' if spots == 1 else 's'}" + (" (run `witnessmap coverage`)" if spots else ""))


def _runtime_line(seen: dict | None) -> str:
    if not seen:
        return "runtime: not measured (no runtime export configured)"
    resolved = seen["explained"] + seen["unexplained"]
    share = f" ({seen['explained_pct']:g}%)" if seen["explained_pct"] is not None else ""
    return (f"runtime: the map explains {seen['explained']} of {resolved} observed edges{share}; "
            f"{seen['unresolved']} unresolved; {seen['silent']} of {seen['checkable']} checkable relations silent")


def coverage_cmd(args) -> int:
    model = _load_model(args.out)
    if "coverage" not in model or "blind_spots" not in model:
        raise ConfigError("this model.json was written by an older Witnessmap; run `witnessmap generate` again")
    if args.json:
        print(json.dumps({"coverage": model["coverage"], "blind_spots": model["blind_spots"]}, indent=2, ensure_ascii=False))
        return EXIT_OK
    if args.outputs:
        seen = (model["coverage"].get("runtime") or {}).get("explained_pct")
        fact = model["coverage"]["relations"]["fact_pct"]
        number = lambda value: "" if value is None else f"{value:g}"
        print(f"drift={len(open_drift(model))}\nfact_pct={number(fact)}\nexplained_pct={number(seen)}"
              f"\nblind_spots={len(model['blind_spots'])}")
        return EXIT_OK
    rels = model["coverage"]["relations"]
    share = f"{rels['fact_pct']:g}%" if rels["fact_pct"] is not None else "n/a"
    print(f"facts: {rels['facts']} of {rels['total']} relations ({share}): {rels['config']} config, {rels['code']} code, "
          f"{rels['observed']} observed; {rels['attested']} attested, {rels['declared']} declared")
    print(_runtime_line(model["coverage"].get("runtime")))
    counts = model["coverage"].get("health")
    print("health: " + (", ".join(f"{n} {state}" for state, n in counts.items() if n) or "no jobs" if counts is not None
                        else "not measured (no run history configured)"))
    failed = model["coverage"]["sources"]["failed"]
    print(f"sources: {model['coverage']['sources']['ok']} read" + (f", {failed} failed" if failed else ""))
    spots = model["blind_spots"]
    print(f"\n{len(spots)} blind spot{'' if len(spots) == 1 else 's'}" + (":" if spots else ""))
    width = max((len(b["kind"]) for b in spots), default=0)
    for b in spots:
        print(f"  {b['kind']:<{width}}  {b['item']}  ({b['detail']})")
    return EXIT_OK


def _load_model(out: str) -> dict:
    path = Path(out) / "model.json"
    if not path.exists():
        raise ConfigError(f"no {path}; run `witnessmap generate` first")
    return json.loads(path.read_text(encoding="utf-8"))


def drift(args) -> int:
    model = _load_model(args.out)
    entries = model["drift"] if args.all else open_drift(model)
    if not entries:
        print("no open drift")
        return EXIT_OK
    status = EXIT_STRICT if args.strict and open_drift(model) else EXIT_OK
    width = max(len(d["kind"]) for d in entries)
    for d in entries:
        accepted = f"  [accepted: {d['accepted']}]" if d.get("accepted") else ""
        detail = f"  ({d['detail']})" if d["detail"] else ""
        print(f"{d['kind']:<{width}}  {d['item']}{detail}{accepted}")
    return status


def explain(args) -> int:
    model = _load_model(args.out)
    ids = {el["id"]: el for el in model["elements"]}
    target = args.element
    if target not in ids:
        close = [i for i in ids if target in i][:8]
        print(f"no element {target!r}" + (f"; did you mean: {', '.join(close)}" if close else ""), file=sys.stderr)
        return EXIT_USAGE
    el = ids[target]
    print(f"{el['id']}  [{el['kind']}]  {el['title']}")
    if el["description"]:
        print(f"  {el['description']}")
    mark = {"config": "config ", "code": "code   ", "observed": "seen   ", "attested": "attest ", "declared": "UNPROVEN"}
    for direction, key, other in (("out", "from", "to"), ("in", "to", "from")):
        rels = [r for r in model["relations"] if r[key] == target or r[key].startswith(target + ".")]
        if not rels:
            continue
        print(f"\n{direction}:")
        for r in rels:
            arrow = "->" if direction == "out" else "<-"
            proof = f" kind:{r['kind_proof']}" if r.get("kind_proof") else ""
            print(f"  {mark[r['verified']]} {r['kind']:<8} {arrow} {r[other]}  {r['title']}{proof}")
            if r["evidence"]:
                print(f"           {r['evidence']}")
    return EXIT_OK


def _docker(args_list: list[str], interactive: bool = False) -> int:
    if not shutil.which("docker"):
        print("docker is required for the LikeC4 site and MCP (or install likec4 with npm and run it yourself)", file=sys.stderr)
        return EXIT_USAGE
    return subprocess.call(["docker", "run", "--rm", *(["-i"] if interactive else []), *args_list])


def site(args) -> int:
    ws = (Path(args.out) / "likec4").resolve()
    if not ws.is_dir():
        print(f"no workspace at {ws}; run `witnessmap generate` first", file=sys.stderr)
        return EXIT_USAGE
    user = ["-u", f"{os.getuid()}:{os.getgid()}"] if hasattr(os, "getuid") else []
    if args.serve:
        print(f"serving the map on http://localhost:{args.port} (Ctrl+C to stop)")
        return _docker([*user, "-p", f"127.0.0.1:{args.port}:5173", "-v", f"{ws}:/ws:ro", "-w", "/ws", LIKEC4_IMAGE,
                        "serve", "--listen", "0.0.0.0", "--port", "5173"])
    dist = (Path(args.out) / ("site-single" if args.single_file else "site")).resolve()
    dist.mkdir(parents=True, exist_ok=True)
    code = _docker(["--network", "none", *user, "-v", f"{ws}:/ws:ro", "-v", f"{dist}:/out", "-w", "/ws", LIKEC4_IMAGE,
                    "build", "--base", "./", "--use-hash-history", "-t", "Witnessmap", "-o", "/out",
                    *(["--output-single-file"] if args.single_file else [])])
    if code == 0:
        if not args.single_file:
            from .report import render

            out = Path(args.out)
            model = _load_model(args.out)
            (dist / "report.html").write_text(render(model, _project(out), "index.html"), encoding="utf-8")
            _write_report(out, model, _project(out))
        print(f"static site in {dist} (serve it with any web server)")
    return code


def mcp(args) -> int:
    """Speak MCP on stdio: Witnessmap's own tools over model.json, or LikeC4's over the generated workspace."""
    if args.server == "witnessmap":
        from .mcpserver import serve

        if not (Path(args.out) / "model.json").is_file():
            print(f"no {Path(args.out) / 'model.json'}; run `witnessmap generate` first", file=sys.stderr)
            return EXIT_USAGE
        try:
            return serve(Path(args.out).resolve())
        except RuntimeError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_USAGE
    ws = (Path(args.out) / "likec4").resolve()
    if not ws.is_dir():
        print(f"no workspace at {ws}; run `witnessmap generate` first", file=sys.stderr)
        return EXIT_USAGE
    return _docker(["--network", "none", "-v", f"{ws}:/ws:ro", "-w", "/ws", LIKEC4_IMAGE, "mcp", "--stdio"], interactive=True)


def init(args) -> int:
    path = Path(args.dir) / "witnessmap.yaml"
    if path.exists():
        print(f"{path} already exists", file=sys.stderr)
        return EXIT_USAGE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(INIT_CONFIG, encoding="utf-8")
    (path.parent / "spec.c4").write_text(default_spec(), encoding="utf-8")
    print(f"wrote {path} and spec.c4; edit the config, then run `witnessmap generate -c {path}`")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="witnessmap", description=__doc__)
    parser.add_argument("--version", action="version", version=f"witnessmap {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="write a starter witnessmap.yaml and spec.c4")
    p.add_argument("dir", nargs="?", default=".")
    p.set_defaults(func=init)

    p = sub.add_parser("generate", help="read the sources, verify the jobs and write model.json + LikeC4")
    p.add_argument("-c", "--config", default="witnessmap.yaml")
    p.add_argument("-o", "--out", default="out")
    p.add_argument("--secrets-file", help="KEY=value file; publishing fails if any value appears in the model")
    p.add_argument("--strict", action="store_true", help="exit 1 when there is open drift")
    p.add_argument("--confine", metavar="DIR",
                   help="read no source outside DIR, links followed (for a config you did not write, as in CI)")
    p.set_defaults(func=generate)

    for name, func, text in (("drift", drift, "list what the map could not prove or place"),
                             ("explain", explain, "show an element's relations and their evidence")):
        p = sub.add_parser(name, help=text)
        p.add_argument("-o", "--out", default="out")
        if name == "drift":
            p.add_argument("--all", action="store_true", help="include accepted drift")
            p.add_argument("--strict", action="store_true", help="exit 1 when there is open drift")
        else:
            p.add_argument("element")
        p.set_defaults(func=func)

    p = sub.add_parser("coverage", help="show how much of the map is fact and what it cannot see")
    p.add_argument("-o", "--out", default="out")
    p.add_argument("--json", action="store_true", help="print the coverage block and the blind spots as JSON")
    p.add_argument("--outputs", action="store_true", help="print key=value lines for CI (drift, fact_pct, explained_pct, blind_spots)")
    p.set_defaults(func=coverage_cmd)

    p = sub.add_parser("site", help="build the browsable LikeC4 site (or --serve it) with the pinned LikeC4 image")
    p.add_argument("-o", "--out", default="out")
    p.add_argument("--serve", action="store_true")
    p.add_argument("--single-file", action="store_true", help="one self-contained HTML file you can open or attach")
    p.add_argument("--port", type=int, default=5173)
    p.set_defaults(func=site)

    p = sub.add_parser("mcp", help="run an MCP server on stdio over the generated map")
    p.add_argument("-o", "--out", default="out")
    p.add_argument("--server", choices=("likec4", "witnessmap"), default="likec4",
                   help="likec4 (default): LikeC4's tools, needs Docker; witnessmap: impact, drift, coverage and "
                        "explain over model.json, needs `pip install witnessmap[mcp]`")
    p.set_defaults(func=mcp)

    p = sub.add_parser("report", help="write report.html: coverage, blind spots, drift and health on one page")
    p.add_argument("-o", "--out", default="out")
    p.set_defaults(func=report)

    p = sub.add_parser("suggest", help="say what to change in witnessmap.yaml for each open drift entry")
    p.add_argument("-o", "--out", default="out")
    p.add_argument("--json", action="store_true", help="machine-readable, for an agent or a script")
    p.set_defaults(func=suggest)

    p = sub.add_parser("export", help="print the map as a Mermaid flowchart")
    p.add_argument("-o", "--out", default="out")
    p.add_argument("--format", choices=("mermaid",), default="mermaid")
    p.add_argument("--element", help="only this element, what is inside it and its direct neighbours")
    p.set_defaults(func=export)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (ConfigError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
