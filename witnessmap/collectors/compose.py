"""Docker Compose files: one element per service, `depends` edges and the URLs the environment points at."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..config import Config
from ..model import Graph, ident, is_within
from ..resolve import Resolver, is_model_call, urls_in
from .. import safeyaml
from . import unique_id
from .n8n import webhook_target

# Exact image names (registry, owner and tag stripped); `nginx-proxy-manager` is not `nginx` on purpose.
IMAGE_KINDS = {
    **dict.fromkeys(("postgres", "postgresql", "mysql", "mariadb", "mongo", "mongodb", "redis", "redis-stack",
                     "valkey", "sqlite"), "datastore"),
    **dict.fromkeys(("nginx", "caddy", "traefik", "haproxy", "nginx-proxy-manager"), "proxy"),
    "n8n": "platform",
    **dict.fromkeys(("ollama", "litellm", "vllm", "vllm-openai"), "llmgateway"),
}


@dataclass
class ComposeHost:
    host: str
    file: str                                   # as written in the config, used in evidence lines
    services: dict[str, dict] = field(default_factory=dict)
    ids: dict[str, str] = field(default_factory=dict)       # service name -> element id
    local: dict[str, str] = field(default_factory=dict)     # name, container_name, hostname -> element id
    proxy: str = ""                             # the service the config names as the proxy, when it is one of these

    @property
    def source(self) -> str:
        return f"compose:{self.host}"


def image_name(image: str) -> str:
    return image.split("@", 1)[0].rsplit("/", 1)[-1].split(":", 1)[0].lower()


def read(cfg: Config, host: str, spec: dict) -> ComposeHost:
    path = cfg.resolve_path(spec["compose"])
    doc = safeyaml.load(path.read_text(encoding="utf-8")) or {}
    services = doc.get("services") if isinstance(doc, dict) else None
    if not isinstance(services, dict):
        raise ValueError(f"{Path(spec['compose']).name}: no `services` mapping")
    named = str(spec.get("proxy") or "")
    return ComposeHost(host, spec["compose"], services, proxy=named if named in services else "")


def _ports(svc: dict) -> str:
    out = []
    for port in svc.get("ports") or []:
        if isinstance(port, dict):
            out.append(f"{port.get('published', '')}:{port.get('target', '')}".strip(":"))
        else:
            out.append(str(port))
    return ", ".join(out)


def add_services(g: Graph, resolver: Resolver, ch: ComposeHost) -> int:
    """First pass: every service becomes an element and its names reach the resolver, before any relation."""
    seen: set[str] = set()
    for name, svc in ch.services.items():
        if not isinstance(svc, dict):
            g.note("unparsed_compose_service", f"{ch.host}.{ident(name)}", "the service is not a mapping")
            continue
        eid = f"{ch.host}.{unique_id(ident(name), seen)}"
        image = str(svc.get("image") or "")
        kind = IMAGE_KINDS.get(image_name(image), "service")
        if kind == "proxy" and ch.proxy and name != ch.proxy:
            kind = "service"  # the config names the proxy: another nginx or caddy on this host only serves something
        g.add(eid, kind, str(name), ch.source, technology=image.split("@", 1)[0] or ("build" if svc.get("build") else ""),
              tags=["llm"] if kind == "llmgateway" else [],
              metadata={"ports": _ports(svc), "profiles": ", ".join(map(str, svc.get("profiles") or []))})
        ch.ids[name] = eid
        for alias in (name, svc.get("container_name"), svc.get("hostname")):
            if alias:
                resolver.add_name(str(alias), eid)
                ch.local.setdefault(str(alias).lower(), eid)
    return len(ch.ids)


def _depends(svc: dict) -> list[str]:
    return [str(d) for d in (svc.get("depends_on") or [])]  # list form, or the keys of the dict form


def _environment(svc: dict) -> list[tuple[str, str]]:
    env = svc.get("environment") or {}
    if isinstance(env, dict):
        return [(str(k), str(v)) for k, v in env.items() if v is not None]
    return [tuple(str(item).split("=", 1)) for item in env if "=" in str(item)]


def add_relations(g: Graph, resolver: Resolver, ch: ComposeHost, webhooks: dict[str, str],
                  n8n_service: str | None = None) -> int:
    """Second pass: depends_on and environment URLs, once every host's names are known."""
    count = 0
    for name, eid in ch.ids.items():
        svc = ch.services[name]
        for dep in _depends(svc):
            target = ch.ids.get(dep)
            if target is None:
                g.note("unresolved_depends_on", eid, dep)
                continue
            g.rel(eid, target, "depends", "depends_on", ch.source, evidence=f"{ch.file}: services.{name}.depends_on")
            count += 1
        for key, value in _environment(svc):
            for url in urls_in(value):
                target = _target(resolver, ch, url, webhooks, n8n_service)
                if target == "":
                    g.note("unresolved_env_url", f"{eid}.{key}", _hostport(resolver, url))
                elif target and not is_within(target, eid) and not is_within(eid, target):
                    kind = "llm" if is_model_call(url, g.elements.get(target, {}).get("tags", [])) else "calls"
                    g.rel(eid, target, kind, key, ch.source, evidence=f"{ch.file}: services.{name}.environment.{key}")
                    count += 1
    return count


def _hostport(resolver: Resolver, url: str) -> str:
    try:
        return resolver.url(url)[1] or "no host"
    except ValueError:
        return "unparseable URL"


def _target(resolver: Resolver, ch: ComposeHost, url: str, webhooks: dict[str, str], n8n_service: str | None) -> str:
    """Element id for a URL, or "" when nothing knows its host. A webhook path wins over the n8n service."""
    try:
        target, hostport = resolver.url(url)
    except ValueError:
        return ""
    host = hostport.rsplit(":", 1)[0] if hostport.rsplit(":", 1)[-1].isdigit() else hostport
    explicit = hostport.lower() in resolver.endpoints or host.lower() in resolver.endpoints
    if not explicit and host.lower() in ch.local:
        target = ch.local[host.lower()]
    workflow = webhook_target(url, webhooks)
    if workflow and (target is None or target == n8n_service):
        return workflow
    return target or ""
