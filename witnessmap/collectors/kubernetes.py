"""Kubernetes manifests: workloads, the Services that name them, Ingress / HTTPRoute and the env URLs they hold.

Reads saved YAML only (multi-document files and `kubectl get -o yaml` lists), never a live cluster. Secret
objects are never read: nothing from them, nor from `secretKeyRef` / `secretRef`, reaches the graph.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from ..config import Config
from ..model import Graph, ident, is_within
from ..resolve import Resolver, is_model_call, urls_in
from .. import safeyaml
from . import unique_id
from .compose import image_name

WORKLOADS = {"Deployment", "StatefulSet", "DaemonSet", "Pod", "Job"}
DATABASES = frozenset("postgres mysql mariadb mongo redis valkey elasticsearch opensearch clickhouse minio rabbitmq "
                      "kafka nats etcd".split())
# Read for env values (ConfigMap) or irrelevant to a dependency map; everything else is a visible blind spot.
QUIET_KINDS = frozenset("""Secret NetworkPolicy ConfigMap Namespace ServiceAccount Role RoleBinding ClusterRole
ClusterRoleBinding PersistentVolumeClaim PersistentVolume StorageClass HorizontalPodAutoscaler
PodDisruptionBudget ResourceQuota LimitRange""".split())
HOST_KEYS = ("_HOST", "_URL", "_ADDR", "_ENDPOINT", "_SERVICE")
HOSTPORT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]*(?::\d+)?$")
SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://(?:[^@/?#]*@)?([^/:?#@]+)(?::(\d+))?")


@dataclass
class Obj:
    file: str
    kind: str
    name: str
    ns: str
    body: dict
    labels: dict = field(default_factory=dict)
    containers: list = field(default_factory=list)

    @property
    def evidence(self) -> str:
        return f"{self.file}: {self.kind}/{self.name}"


def _d(value) -> dict:
    return value if isinstance(value, dict) else {}


def _l(value) -> list:
    return value if isinstance(value, list) else []


def _documents(path: Path) -> list:
    return safeyaml.load_all(path.read_text(encoding="utf-8"))  # YAMLError is the caller's "failed source"


def _flatten(doc, out: list) -> None:
    stack = [doc]
    while stack:
        item = stack.pop()
        if isinstance(item, dict) and str(item.get("kind", "")).endswith("List") and isinstance(item.get("items"), list):
            stack.extend(reversed(item["items"]))
        else:
            out.append(item)


def _pod_spec(kind: str, body: dict) -> tuple[dict, dict]:
    """(labels, pod spec) of the pod template a workload would run."""
    spec = _d(body.get("spec"))
    if kind == "Pod":
        return _d(_d(body.get("metadata")).get("labels")), spec
    if kind == "CronJob":
        spec = _d(_d(spec.get("jobTemplate")).get("spec"))
    template = _d(spec.get("template"))
    return _d(_d(template.get("metadata")).get("labels")), _d(template.get("spec"))


def _technology(image: str) -> str:
    image = image.split("@", 1)[0]
    head, _, rest = image.partition("/")
    return rest if rest and ("." in head or ":" in head or head == "localhost") else image


def _main_image(containers: list) -> str:
    return str(_d(containers[0]).get("image") or "") if containers else ""


class Collector:
    def __init__(self, g: Graph, resolver: Resolver, cluster: str):
        self.g, self.resolver, self.cluster = g, resolver, cluster
        self.seen: set[str] = set()
        self.ns_added: set[str] = set()
        self.configmaps: dict[tuple[str, str], dict] = {}
        self.workloads: list[tuple[str, Obj]] = []
        self.by_ns: dict[str, list[tuple[str, Obj]]] = {}
        self.services: dict[tuple[str, str], str] = {}

    def namespace(self, ns: str) -> str:
        nid = f"{self.cluster}.{ident(ns)}"
        if nid not in self.ns_added:
            self.ns_added.add(nid)
            self.g.add(nid, "group", ns, "kubernetes")
        return nid

    def new_id(self, obj: Obj) -> str:
        return unique_id(f"{self.namespace(obj.ns)}.{ident(obj.name)}", self.seen)

    def add_workload(self, obj: Obj) -> None:
        labels, pod = _pod_spec(obj.kind, obj.body)
        obj.labels = {str(k): str(v) for k, v in labels.items()}
        obj.containers = [c for c in _l(pod.get("containers")) if isinstance(c, dict)]
        eid = self.new_id(obj)
        image = _main_image(obj.containers)
        meta = {"workload": obj.kind, "namespace": obj.ns}
        replicas = _d(obj.body.get("spec")).get("replicas")
        if isinstance(replicas, int) and not isinstance(replicas, bool):
            meta["replicas"] = replicas
        if obj.kind == "CronJob":
            spec = _d(obj.body.get("spec"))
            meta.update(trigger="cronjob", schedule=str(spec.get("schedule") or ""))
            stopped = spec.get("suspend") is True
            self.g.add(eid, "job", obj.name, "kubernetes", technology=_technology(image), metadata=meta,
                       tags=["stopped"] if stopped else [])
        else:
            kind = "datastore" if image_name(image) in DATABASES else "service"
            self.g.add(eid, kind, obj.name, "kubernetes", technology=_technology(image), metadata=meta)
        self.workloads.append((eid, obj))
        self.by_ns.setdefault(obj.ns, []).append((eid, obj))

    def register(self, name: str, ns: str, target: str) -> None:
        self.services[(ns, name.lower())] = target
        for alias in (name, f"{name}.{ns}", f"{name}.{ns}.svc", f"{name}.{ns}.svc.cluster.local"):
            self.resolver.add_name(alias, target)

    def add_service(self, obj: Obj) -> None:
        spec = _d(obj.body.get("spec"))
        if spec.get("type") == "ExternalName":
            host = str(spec.get("externalName") or "")
            target = self.resolver.host(host) if host else None
            if target:
                self.register(obj.name, obj.ns, target)
            else:
                self.g.note("unresolved_external_name", f"{obj.ns}/{obj.name}", host)
            return
        selector = {str(k): str(v) for k, v in _d(spec.get("selector")).items()}
        match = next((eid for eid, w in self.by_ns.get(obj.ns, [])
                      if selector and w.kind != "CronJob" and selector.items() <= w.labels.items()), None)
        if match:
            self.register(obj.name, obj.ns, match)
        else:
            self.g.note("service_without_workload", f"{obj.ns}/{obj.name}")

    def lookup(self, hostport: str, ns: str) -> str | None:
        host = re.sub(r":\d+$", "", hostport.lower())
        parts = host.split(".")
        if len(parts) == 1 and (ns, host) in self.services:
            return self.services[(ns, host)]
        if len(parts) >= 2 and (parts[1], parts[0]) in self.services and (len(parts) == 2 or parts[2:3] == ["svc"]):
            return self.services[(parts[1], parts[0])]
        return self.resolver.host(hostport)

    def add_route(self, obj: Obj, routes: list[tuple[str, str, str]]) -> None:
        """One proxy element per object; `routes` are (host, namespace, service name) triples."""
        eid = self.new_id(obj)
        self.g.add(eid, "proxy", obj.name, "kubernetes", metadata={"workload": obj.kind, "namespace": obj.ns})
        for host, ns, svc in routes:
            target = self.services.get((ns, svc.lower()))
            if target is None:
                self.g.note("unresolved_backend", f"{obj.ns}/{obj.name}", svc)
            else:
                self.g.rel(eid, target, "routes", host, "kubernetes", evidence=obj.evidence)

    def add_ingress(self, obj: Obj) -> None:
        spec = _d(obj.body.get("spec"))
        routes = []
        default = _d(_d(spec.get("defaultBackend")).get("service")).get("name")
        if default:
            routes.append(("*", obj.ns, str(default)))
        for rule in _l(spec.get("rules")):
            rule = _d(rule)
            for path in _l(_d(rule.get("http")).get("paths")):
                name = _d(_d(_d(path).get("backend")).get("service")).get("name")
                if name:
                    routes.append((str(rule.get("host") or "*"), obj.ns, str(name)))
        self.add_route(obj, routes)

    def add_httproute(self, obj: Obj) -> None:
        spec = _d(obj.body.get("spec"))
        hosts = [str(h) for h in _l(spec.get("hostnames"))] or ["*"]
        routes = []
        for rule in _l(spec.get("rules")):
            for ref in _l(_d(rule).get("backendRefs")):
                ref = _d(ref)
                if not ref.get("name"):
                    continue
                if ref.get("kind", "Service") == "Service":
                    routes += [(h, str(ref.get("namespace") or obj.ns), str(ref["name"])) for h in hosts]
                else:
                    self.g.note("unresolved_backend", f"{obj.ns}/{obj.name}", str(ref["name"]))
        self.add_route(obj, routes)

    def env_values(self, obj: Obj, container: dict) -> list[tuple[str, str]]:
        out = []
        for ref in _l(container.get("envFrom")):
            cm = _d(_d(ref).get("configMapRef"))
            prefix = str(_d(ref).get("prefix") or "")
            for key, value in _d(self.configmaps.get((obj.ns, str(cm.get("name"))))).items():
                out.append((prefix + str(key), str(value)))
        for entry in _l(container.get("env")):
            entry = _d(entry)
            name = entry.get("name")
            if not name:
                continue
            if entry.get("value") is not None:
                out.append((str(name), str(entry["value"])))
                continue
            cm = _d(_d(entry.get("valueFrom")).get("configMapKeyRef"))
            data = self.configmaps.get((obj.ns, str(cm.get("name"))))
            if data is not None and cm.get("key") in data:
                out.append((str(name), str(data[cm["key"]])))
        return out

    def add_env(self, eid: str, obj: Obj) -> None:
        for container in obj.containers:
            for key, value in self.env_values(obj, container):
                for hostport, url in self.references(key, value):
                    self.link(eid, obj, key, hostport, url)

    def references(self, key: str, value: str) -> list[tuple[str, str]]:
        found = []
        for url in urls_in(value):
            try:
                found.append((self.resolver.url(url)[1] or "no host", url))
            except ValueError:
                found.append(("unparseable URL", url))
        if found or not key.upper().endswith(HOST_KEYS):
            return found
        value = value.strip()
        scheme = SCHEME_RE.match(value)
        if scheme:
            return [(scheme.group(1) + (f":{scheme.group(2)}" if scheme.group(2) else ""), "")]
        return [(value, "")] if HOSTPORT_RE.match(value) else []

    def link(self, eid: str, obj: Obj, key: str, hostport: str, url: str) -> None:
        target = self.lookup(hostport, obj.ns) if hostport not in ("no host", "unparseable URL") else None
        if target is None:
            if url or re.search(r":\d+$|\.", hostport):
                self.g.note("unresolved_env_url", f"{eid}.{key}", hostport)
        elif not is_within(target, eid) and not is_within(eid, target):
            llm = url and is_model_call(url, self.g.elements.get(target, {}).get("tags", []))
            self.g.rel(eid, target, "llm" if llm else "calls", key, "kubernetes",
                       evidence=f"{obj.evidence} env {key}")


def collect(cfg: Config, g: Graph, resolver: Resolver) -> int:
    spec = cfg.section("kubernetes", {})
    files = [p for p in cfg.glob(str(spec["manifests"])) if p.is_file()]
    if not files:
        raise FileNotFoundError(f"kubernetes: no file matches {spec['manifests']}")
    before = len(g.elements) + len(g.relations)
    cluster = ident(spec.get("cluster") or "cluster")
    g.add(cluster, "host", str(spec.get("title") or spec.get("cluster") or "cluster"), "kubernetes")
    c = Collector(g, resolver, cluster)
    c.seen.add(cluster)

    objs: list[Obj] = []
    unknown: Counter = Counter()
    for path in files:
        flat: list = []
        for doc in _documents(path):
            _flatten(doc, flat)
        for n, doc in enumerate(flat, 1):
            if doc is None:
                continue
            kind = doc.get("kind") if isinstance(doc, dict) else None
            meta = _d(doc.get("metadata")) if isinstance(doc, dict) else {}
            name = meta.get("name")
            if not isinstance(kind, str) or not kind:
                g.note("unparsed_manifest", path.name, f"document {n} has no `kind`")
            elif kind == "Secret" or kind in QUIET_KINDS and kind != "ConfigMap":
                continue
            elif kind not in WORKLOADS | {"CronJob", "Service", "Ingress", "HTTPRoute", "ConfigMap"}:
                unknown[kind] += 1
            elif not name or not isinstance(name, (str, int)):
                g.note("unparsed_manifest", path.name, f"{kind} document {n} has no metadata.name")
            else:
                ns = str(meta.get("namespace") or "default")
                objs.append(Obj(path.name, kind, str(name), ns, doc))

    for obj in objs:
        if obj.kind == "ConfigMap":
            c.configmaps[(obj.ns, obj.name)] = {str(k): v for k, v in _d(obj.body.get("data")).items()
                                                if v is not None}
        elif obj.kind in WORKLOADS or obj.kind == "CronJob":
            c.add_workload(obj)
    for obj in objs:
        if obj.kind == "Service":
            c.add_service(obj)
    for obj in objs:
        if obj.kind == "Ingress":
            c.add_ingress(obj)
        elif obj.kind == "HTTPRoute":
            c.add_httproute(obj)
    for eid, obj in c.workloads:
        c.add_env(eid, obj)
    for kind, count in sorted(unknown.items()):
        g.note("unknown_manifest_kind", kind, str(count))
    return len(g.elements) + len(g.relations) - before
