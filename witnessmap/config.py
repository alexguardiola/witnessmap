"""witnessmap.yaml: what to read and what people know that no file says.

Paths are relative to the config file. Every section is optional except `project`.

  project: acorn-lab
  hosts:                          # one top-level element per machine
    lab:
      title: Lab server
      compose: docker-compose.yml # Docker Compose file
      crontab: crontab.txt        # crontab in `crontab -l` format
      systemd: systemd/           # directory with .timer and .service units
      caddyfile: Caddyfile        # reverse proxy routes (also `nginx: nginx.conf` or a conf.d directory;
                                  # Traefik labels are read from the Compose file itself)
      proxy: caddy                # optional: the Compose service that is the proxy, when the image does not say
                                  # (with it set, other nginx/caddy services of the host are plain services)
      code_root: .                # where the code the jobs run lives (for the verifier)
      path_map: {/opt/lab: .}     # absolute paths in commands -> local copy of that code
  n8n:
    service: lab.n8n              # element id of the n8n service (from compose)
    exports: n8n/*.json           # workflow exports (n8n export:workflow or the editor's download)
  powerplatform:
    inventory: powerplatform/inventory-*.json   # Resource Graph query pages
    connectors: powerplatform/connectors.json   # connector catalog (optional)
  kubernetes:
    manifests: k8s/*.yaml         # saved manifests or `kubectl get ... -o yaml`
    cluster: cluster              # id of the cluster element
  terraform:
    state: infra/*.json           # `terraform show -json` or `tofu show -json` (state or plan)
    id: infra                     # id of the root element
  runtime: {jaeger: runtime/dependencies.json, names: {notes-api: lab.notes_api}}   # see runtime.py
  health: {healthchecks: health/checks.json}                                       # see health.py
  endpoints: {"192.0.2.10:11434": gpu.ollama}  # host[:port] -> element id for URLs no other source names
  externals:
    telegram: {title: Telegram, domains: [api.telegram.org], description: ...}
  people:
    owner: {title: Owner, description: ...}
  elements:                       # anything no source discovers
    gpu: {kind: host, title: GPU box}
    gpu.ollama: {kind: llmgateway, title: Ollama, tags: [llm]}
  relations:                      # edges no source shows; say how you know
    - {from: owner, to: lab.api, kind: calls, title: browser, verified: attested, reason: "I use it daily"}
  jobs:                           # keyed by job element id (<host>.jobs.<name>)
    lab.jobs.backup:
      description: Nightly database dump
      area: backups
      touches:
        - {to: lab.db, kind: reads}
        - {to: telegram, kind: notifies, attest: "the helper script sends it"}
      touches_ignore: [{to: lab.api, reason: "health check only"}]
      verify_skip: "binary without source"   # optional: trust the touches, say why
      expect: 1d                             # optional: how often it must run (health)
  hints:                          # code that names a target without a URL
    - {match: 'pg_dump', to: lab.db}
  accepted_drift: [{kind: touches_candidate, item: "lab.jobs.report -> lab.api", reason: "..."}]
  invariants: {min_counts: {job: 2}, must_have: [{from: lab.jobs.backup, to: lab.db}], max_drop_pct: 30,
               min_fact_pct: 80, min_explained_pct: 70, max_blind_spots: 5}
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

import yaml

from . import safeyaml
from .model import CLAIMS, NAME_RE

TOP_KEYS = {"project", "hosts", "n8n", "powerplatform", "kubernetes", "terraform", "runtime", "health", "endpoints",
            "externals", "people", "elements", "relations", "jobs", "hints", "accepted_drift", "invariants"}


SOURCE_GLOBS = {"n8n": ("exports",), "powerplatform": ("inventory", "connectors"), "kubernetes": ("manifests",),
                "terraform": ("state",)}


class ConfigError(ValueError):
    pass


class PathOutsideRootError(ConfigError):
    """The config names a file outside the directory the run is confined to."""


@dataclass
class Config:
    path: Path
    data: dict = field(default_factory=dict)
    confine: Path | None = None  # with it, no source outside this directory is read (links are followed first)

    @property
    def root(self) -> Path:
        return self.path.parent

    @property
    def project(self) -> str:
        return self.data["project"]

    def section(self, name: str, default=None):
        value = self.data.get(name)
        return default if value is None else value

    def resolve_path(self, value: str) -> Path:
        return self.inside((self.root / value).resolve())

    def inside(self, path: Path) -> Path:
        """`path` itself, or PathOutsideRootError when the run is confined and it resolves outside the directory.
        The message names what the config wrote, never the resolved target."""
        if self.confine is not None and not path.resolve().is_relative_to(self.confine):
            raise PathOutsideRootError("a path in the config leads outside the --confine directory")
        return path

    @cached_property
    def source_files(self) -> frozenset[str]:
        """Resolved paths of the inputs the collectors read. A job that names one of them (a deploy script and its
        Compose file) is not calling what that file describes; the collector already says what it means."""
        out: set[Path] = set()
        for spec in (self.section("hosts", {}) or {}).values():
            for key in ("compose", "crontab", "caddyfile"):
                if isinstance(spec, dict) and isinstance(spec.get(key), str):
                    try:
                        out.add(self.resolve_path(spec[key]))
                    except (OSError, ValueError):  # that host's own collector reports it
                        continue
        for section, keys in SOURCE_GLOBS.items():
            spec = self.section(section, {})
            for key in keys:
                value = spec.get(key) if isinstance(spec, dict) else None
                for pattern in [value] if isinstance(value, str) else (value if isinstance(value, list) else []):
                    try:
                        out.update(p.resolve() for p in self.glob(str(pattern)))
                    except (OSError, ValueError, NotImplementedError):  # the collector reports it as a failed source
                        continue
        return frozenset(str(p) for p in out)

    def check_output(self, out: str | Path) -> None:
        """With --confine, refuse an output path that goes through a link someone placed inside the directory:
        `out/model.json` linked to a file elsewhere would be read as the previous model and overwritten. A link
        outside the directory was put there by whoever runs the command, as was `out` itself."""
        if self.confine is None:
            return

        def refuse_link_in(where: Path, name: str) -> None:
            where = where.resolve()  # it holds no links by now; this only canonicalizes a spelling such as `//dir`
            if where.is_relative_to(self.confine):
                shown = (where / name).relative_to(self.confine).as_posix()
                raise ConfigError(f"--confine: {shown} is a symbolic link; the output is never written through one")

        # Resolve the path generate writes to the way the system does, one component and one link hop at a time,
        # so every link met on the way is seen: after `..`, after a missing directory, inside a chain of links.
        given = Path(out).absolute()
        current, pending, hops = Path(given.anchor), list(given.parts[1:]), 0
        while pending:
            part = pending.pop(0)
            if part == "..":
                current = current.parent
                continue
            step = current / part
            if not step.is_symlink():
                current = step
                continue
            refuse_link_in(current, part)
            hops += 1
            if hops > 40:
                raise ConfigError(f"--confine: too many symbolic links in {out}")
            target = Path(os.readlink(step))
            if target.is_absolute():
                current = Path(target.anchor)
            pending = list(target.parts[1:] if target.is_absolute() else target.parts) + pending

        def unreadable(exc: OSError) -> None:
            raise ConfigError(f"--confine: cannot list {exc.filename} to check it for symbolic links") from exc

        if current.is_dir():
            for top, dirs, files in os.walk(current, onerror=unreadable):
                for name in dirs + files:
                    if (Path(top) / name).is_symlink():
                        refuse_link_in(Path(top), name)

    def glob(self, pattern: str) -> list[Path]:
        given = Path(pattern).expanduser()
        # Glob from the literal part before the first wildcard. The config directory is always literal, so a
        # checkout named `lab[1]` is not read as a character class; an absolute pattern starts at its anchor.
        fixed, parts = (Path(given.anchor), given.parts[1:]) if given.is_absolute() else (self.root, given.parts)
        rest = list(parts)
        while rest and not any(ch in rest[0] for ch in "*?["):
            fixed /= rest.pop(0)
        self.inside(fixed)  # confined even when nothing matches
        if not rest:
            return [fixed] if fixed.exists() else []
        return sorted(self.inside(p) for p in fixed.glob(str(Path(*rest))))


def _id_ok(value: str) -> bool:
    return bool(value) and all(NAME_RE.match(part) for part in str(value).split("."))


def load(path: str | Path, confine: str | Path | None = None) -> Config:
    path = Path(path).resolve()
    if confine is not None:
        confine = Path(confine).expanduser().resolve()
        if not confine.is_dir():
            raise ConfigError(f"--confine: {confine} is not a directory")
    if not path.is_file():
        raise ConfigError(f"no config at {path} (create one with `witnessmap init`)")
    if confine is not None and not path.is_relative_to(confine):
        raise ConfigError(f"--confine: the config {path.name} is outside {confine} (links followed)")
    try:
        data = safeyaml.load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path.name}: invalid YAML: {exc}") from exc
    errors = check(data)
    if errors:
        raise ConfigError(f"{path.name}:\n  " + "\n  ".join(errors))
    return Config(path, data, confine)


MAPPINGS = ("hosts", "n8n", "powerplatform", "kubernetes", "terraform", "runtime", "health", "endpoints", "externals",
            "people", "elements", "jobs", "invariants")
LISTS = ("relations", "hints", "accepted_drift")


def check(data: dict) -> list[str]:
    """Shape errors a person can fix; collectors trust a config that passes."""
    errors = []
    if not isinstance(data, dict):
        return ["the config must be a mapping"]
    unknown = set(data) - TOP_KEYS
    if unknown:
        errors.append(f"unknown keys: {', '.join(sorted(unknown))}")
    if not data.get("project") or not re.fullmatch(r"[^\W_][\w .-]*", str(data.get("project"))):
        errors.append("project: a short name is required (letters, digits, space, _ . -)")
    bad = [k for k in MAPPINGS if data.get(k) is not None and not isinstance(data[k], dict)]
    bad += [k for k in LISTS if data.get(k) is not None and not isinstance(data[k], list)]
    errors += [f"{k}: must be a {'mapping' if k in MAPPINGS else 'list'}" for k in bad]
    section = lambda k, empty: empty if k in bad or data.get(k) is None else data[k]
    for name, spec in section("hosts", {}).items():
        if not NAME_RE.match(str(name)):
            errors.append(f"hosts.{name}: use [a-z][a-z0-9_]*")
        if spec is not None and not isinstance(spec, dict):
            errors.append(f"hosts.{name}: must be a mapping")
    for group in ("externals", "people", "elements"):
        for name, spec in section(group, {}).items():
            if not _id_ok(name):
                errors.append(f"{group}.{name}: not a valid id")
            if spec is not None and not isinstance(spec, dict):
                errors.append(f"{group}.{name}: must be a mapping")
            elif group == "elements" and not (spec and spec.get("kind") and spec.get("title")):
                errors.append(f"elements.{name}: kind and title are required")
    for i, rel in enumerate(section("relations", [])):
        if not isinstance(rel, dict) or not all(rel.get(k) for k in ("from", "to", "kind")):
            errors.append(f"relations[{i}]: from, to and kind are required")
            continue
        if rel.get("verified", "declared") not in CLAIMS:
            errors.append(f"relations[{i}]: verified must be attested or declared (facts come from sources)")
        if rel.get("verified") == "attested" and not rel.get("reason"):
            errors.append(f"relations[{i}]: attested needs a reason")
    for job, spec in section("jobs", {}).items():
        if not _id_ok(job):
            errors.append(f"jobs.{job}: not a valid id")
        if spec is not None and not isinstance(spec, dict):
            errors.append(f"jobs.{job}: must be a mapping")
            continue
        touches = (spec or {}).get("touches") or []
        if not isinstance(touches, list):
            errors.append(f"jobs.{job}.touches: must be a list")
            continue
        for j, touch in enumerate(touches):
            if not isinstance(touch, dict) or not touch.get("to") or not touch.get("kind"):
                errors.append(f"jobs.{job}.touches[{j}]: to and kind are required")
    for i, hint in enumerate(section("hints", [])):
        if not isinstance(hint, dict) or not hint.get("match") or not hint.get("to"):
            errors.append(f"hints[{i}]: match and to are required")
            continue
        try:
            re.compile(str(hint["match"]))
        except re.error as exc:
            errors.append(f"hints[{i}]: bad regex: {exc}")
    for i, rule in enumerate(section("accepted_drift", [])):
        if not isinstance(rule, dict):
            errors.append(f"accepted_drift[{i}]: must be a mapping with kind, item and reason")
    inv = section("invariants", {})
    for key in ("min_counts",):
        counts = inv.get(key) or {}
        if not isinstance(counts, dict):
            errors.append(f"invariants.{key}: must be a mapping")
            continue
        for name, value in counts.items():
            if not isinstance(value, int) or isinstance(value, bool):
                errors.append(f"invariants.min_counts.{name}: must be a whole number")
    if inv.get("must_have") is not None and not isinstance(inv["must_have"], list):
        errors.append("invariants.must_have: must be a list")
    for key in ("max_drop_pct", "min_fact_pct", "min_explained_pct", "max_blind_spots"):
        if inv.get(key) is not None and (not isinstance(inv[key], (int, float)) or isinstance(inv[key], bool)):
            errors.append(f"invariants.{key}: must be a number")
    errors += _check_sources(section)
    return errors


def _check_sources(section) -> list[str]:
    """Shape of the sections that only point at files; their contents are checked when they are read."""
    errors = []
    runtime = section("runtime", {})
    known = {"jaeger", "prometheus", "prometheus_labels", "hubble", "edges", "names", "ignore", "window", "silent"}
    if set(runtime) - known:
        errors.append(f"runtime: unknown keys: {', '.join(sorted(set(runtime) - known))}")
    labels = runtime.get("prometheus_labels")
    if labels is not None and not (isinstance(labels, list) and len(labels) == 2 and all(isinstance(x, str) for x in labels)):
        errors.append("runtime.prometheus_labels: must be two label names, caller first")
    for name, key, kind in (("runtime", "names", dict), ("runtime", "ignore", list), ("health", "names", dict)):
        value = section(name, {}).get(key)
        if value is not None and not isinstance(value, kind):
            errors.append(f"{name}.{key}: must be a {'mapping' if kind is dict else 'list'}")
    for name, target in list((runtime.get("names") or {}).items()) if isinstance(runtime.get("names"), dict) else []:
        if not _id_ok(target):
            errors.append(f"runtime.names.{name}: {target!r} is not a valid element id")
    health = section("health", {})
    if set(health) - {"healthchecks", "runs", "names"}:
        errors.append(f"health: unknown keys: {', '.join(sorted(set(health) - {'healthchecks', 'runs', 'names'}))}")
    for name, required in (("kubernetes", "manifests"), ("terraform", "state")):
        spec = section(name, None)
        if spec is not None and not spec.get(required):
            errors.append(f"{name}.{required}: a file pattern is required")
    for name in ("kubernetes", "terraform"):
        root = section(name, {}).get("cluster" if name == "kubernetes" else "id")
        if root is not None and not NAME_RE.match(str(root)):
            errors.append(f"{name}: the element id must use [a-z][a-z0-9_]*")
    for job, spec in section("jobs", {}).items():
        expect = spec.get("expect") if isinstance(spec, dict) else None
        if expect is not None and not re.fullmatch(r"\s*\d+\s*[mhdw]\s*", str(expect)):
            errors.append(f"jobs.{job}.expect: use a number and a unit, like 30m, 6h, 1d or 1w")
    return errors
