"""Collectors read one kind of input each and fill the shared Graph.

A collector either succeeds or raises; `run_source` records the outcome in `graph.sources` so one broken
input never stops the others. Whatever cannot be placed becomes `graph.note(...)`, never a silent drop.
"""
from dataclasses import dataclass, field
from typing import Callable

import yaml

from ..config import Config
from ..model import Graph, Job
from ..resolve import Resolver


def unique_id(base: str, seen: set[str]) -> str:
    """`base`, or `base_2`, `base_3`... when two inputs map to the same id; remembers what it hands out."""
    candidate, n = base, 1
    while candidate in seen:
        n += 1
        candidate = f"{base}_{n}"
    seen.add(candidate)
    return candidate


def describe_error(exc: Exception, cfg: Config) -> str:
    """One line for model.json: the error without the machine's absolute config directory.

    A YAML error message quotes the line it failed on, which may be the very secret the file holds: only its
    position is kept.
    """
    if isinstance(exc, yaml.YAMLError):
        mark = getattr(exc, "problem_mark", None)
        where = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
        return f"{type(exc).__name__}: invalid YAML{where}"
    return f"{type(exc).__name__}: {exc}".replace(str(cfg.root), ".")


def run_source(cfg: Config, g: Graph, name: str, fn: Callable[[], int], *, keep: bool = False) -> bool:
    """Run one collector step. `keep` leaves an earlier successful record in place (second passes)."""
    try:
        count = fn()
    except Exception as exc:  # noqa: BLE001 - a failing source must never abort the others
        g.sources[name] = {**g.sources.get(name, {"count": 0}), "ok": False, "error": describe_error(exc, cfg)}
        return False
    if not keep:
        g.source(name, True, count=count)
    return True


from . import annotations, compose, jobs, kubernetes, n8n, powerplatform, proxy, terraform  # noqa: E402  (they use the helpers above)


@dataclass
class Collected:
    graph: Graph
    resolver: Resolver
    jobs: list[Job] = field(default_factory=list)
    webhooks: dict[str, str] = field(default_factory=dict)  # webhook path -> workflow element id (never in the model)


def collect_all(cfg: Config) -> Collected:
    g = Graph()
    resolver = Resolver(cfg.section("endpoints", {}))
    out = Collected(g, resolver)
    hosts = {name: (spec or {}) for name, spec in cfg.section("hosts", {}).items()}

    run_source(cfg, g, "config", lambda: annotations.apply(cfg, g, resolver))

    parsed: dict[str, compose.ComposeHost] = {}
    for host, spec in hosts.items():
        if spec.get("compose"):
            def add_services(host=host, spec=spec):
                parsed[host] = compose.read(cfg, host, spec)
                return compose.add_services(g, resolver, parsed[host])
            run_source(cfg, g, f"compose:{host}", add_services)

    # Terraform and Kubernetes go before anything that resolves URLs: they add the names those URLs use.
    if cfg.section("terraform"):
        run_source(cfg, g, "terraform", lambda: terraform.collect(cfg, g, resolver))
    if cfg.section("kubernetes"):
        run_source(cfg, g, "kubernetes", lambda: kubernetes.collect(cfg, g, resolver))

    if cfg.section("n8n"):
        run_source(cfg, g, "n8n", lambda: n8n.collect(cfg, g, resolver, out.webhooks))

    n8n_service = cfg.section("n8n", {}).get("service")
    for host, ch in parsed.items():
        run_source(cfg, g, f"compose:{host}",
                   lambda ch=ch: compose.add_relations(g, resolver, ch, out.webhooks, n8n_service), keep=True)

    for host, spec in hosts.items():
        for key, reader in (("caddyfile", proxy.collect_caddy), ("nginx", proxy.collect_nginx)):
            if spec.get(key):
                run_source(cfg, g, f"{key.removesuffix('file')}:{host}",
                           lambda host=host, spec=spec, reader=reader: reader(cfg, g, resolver, host, spec))
        ch = parsed.get(host)
        if ch and any(proxy.traefik_labels(svc) for svc in ch.services.values() if isinstance(svc, dict)):
            run_source(cfg, g, f"traefik:{host}", lambda ch=ch: proxy.collect_traefik(g, resolver, ch))

    if cfg.section("powerplatform"):
        run_source(cfg, g, "powerplatform", lambda: powerplatform.collect(cfg, g))

    produced: set[str] = set()
    for host, spec in hosts.items():
        seen: set[str] = set()
        for key, section, reader in (("crontab", "cron", jobs.read_crontab), ("systemd", "systemd", jobs.read_systemd)):
            if spec.get(key):
                def read(host=host, spec=spec, reader=reader, seen=seen):
                    found = reader(cfg, g, host, spec, seen)
                    out.jobs.extend(found)
                    produced.update(j.id for j in found)
                    return len(found)
                run_source(cfg, g, f"{section}:{host}", read)
    jobs.note_unmatched_config(cfg, g, produced)
    return out
