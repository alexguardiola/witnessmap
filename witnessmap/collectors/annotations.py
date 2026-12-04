"""What people know that no file says: hosts, externals, people, free elements and attested relations."""
from __future__ import annotations

from ..config import Config
from ..model import Graph
from ..resolve import Resolver

SOURCE = "config"


def _add(g: Graph, element_id: str, kind: str, spec: dict) -> None:
    g.add(element_id, kind, spec.get("title") or element_id.rsplit(".", 1)[-1], SOURCE,
          description=spec.get("description") or "", technology=spec.get("technology") or "",
          tags=spec.get("tags") or [], metadata=spec.get("metadata") or {}, links=spec.get("links") or [])


def apply(cfg: Config, g: Graph, resolver: Resolver) -> int:
    """Fill the graph from witnessmap.yaml; returns how many elements and relations it declared."""
    count = 0
    for host, spec in cfg.section("hosts", {}).items():
        _add(g, host, "host", spec or {})
        count += 1
    for key, spec in cfg.section("externals", {}).items():
        spec = spec or {}
        _add(g, key, "external", spec)
        domains = spec.get("domains") or []
        for domain in [domains] if isinstance(domains, str) else domains:
            resolver.add_domain(str(domain), key)
        count += 1
    for key, spec in cfg.section("people", {}).items():
        _add(g, key, "person", spec or {})
        count += 1
    for key, spec in cfg.section("elements", {}).items():
        _add(g, key, spec["kind"], spec)
        count += 1
    for rel in cfg.section("relations", []):
        verified = rel.get("verified", "declared")
        evidence = f"attested: {rel['reason']}" if verified == "attested" else ""
        g.rel(rel["from"], rel["to"], rel["kind"], rel.get("title") or "", SOURCE,
              technology=rel.get("technology") or "", evidence=evidence, verified=verified)
        count += 1
    return count
