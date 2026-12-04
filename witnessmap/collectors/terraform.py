"""Terraform / OpenTofu `show -json` of a state or a saved plan -> modules, managed resources and their dependencies.

A state is read from `values.root_module`, a plan from `planned_values.root_module`; a plan's `configuration` adds
the references between resources. Saved files only: nothing runs terraform, tofu or a provider.

Attribute values hold passwords and connection strings, so none of them reaches the model. The one exception is a
plain, non-sensitive hostname or IP (`endpoint`, `dns_name`, ...), which goes to the resolver only, so URLs found by
other collectors resolve to the resource that owns that host.
"""
from __future__ import annotations

import json
import re
from fnmatch import fnmatch
from pathlib import Path

from ..config import Config
from ..model import Graph, ident
from ..resolve import Resolver
from . import unique_id

SOURCE = "terraform"
DATASTORE = ("*_db_instance", "*_rds_cluster*", "*sql_database*", "*_postgresql*", "*_redis*", "*_elasticache*",
             "*_bucket", "*_storage_account", "*_dynamodb_table", "*_sqs_queue", "*_pubsub_topic", "*_volume",
             "*_disk")
PROXY = ("*_lb", "*_alb", "*_load_balancer*", "*_api_gateway*", "*_cloudfront_distribution", "*_ingress*",
         "*_frontdoor*")
HOST_KEYS = ("endpoint", "address", "dns_name", "fqdn", "domain_name", "private_ip", "public_ip", "hostname",
             "bucket_regional_domain_name")
HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9.\-]*[a-z0-9])?$")
NOT_RESOURCES = {"var", "local", "each", "count", "path", "self", "terraform", "data", "module"}


def kind_of(rtype: str) -> str:
    if any(fnmatch(rtype, p) for p in PROXY):
        return "proxy"
    if any(fnmatch(rtype, p) for p in DATASTORE):
        return "datastore"
    return "service"


def split_address(address: str) -> list[str]:
    """Split on dots outside brackets and quotes: `module.a["x.y"].aws_s3_bucket.b[0]`."""
    parts, buf, depth, quoted, i = [], [], 0, False, 0
    while i < len(address):
        ch = address[i]
        if quoted:
            if ch == "\\":
                buf.append(address[i:i + 2])
                i += 2
                continue
            quoted = ch != '"'
        elif ch == '"':
            quoted = True
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth = max(depth - 1, 0)
        elif ch == "." and depth == 0:
            parts.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    parts.append("".join(buf))
    return parts


def strip_index(part: str) -> str:
    return part.split("[", 1)[0]


def split_index(part: str) -> tuple[str, str]:
    name, _, rest = part.partition("[")
    return name, f"[{rest}" if rest else ""


def resource_key(address: str) -> str | None:
    """`module.a.aws_x.y` for any address or reference that names a managed resource, else None."""
    tokens = [strip_index(t) for t in split_address(address)]
    prefix: list[str] = []
    while len(tokens) >= 2 and tokens[0] == "module":
        prefix += tokens[:2]
        tokens = tokens[2:]
    if len(tokens) < 2 or tokens[0] in NOT_RESOURCES or "_" not in tokens[0]:
        return None
    return ".".join(prefix + tokens[:2])


def provider_name(value) -> str:
    return str(value or "").rsplit("/", 1)[-1]


def host_of(value) -> str | None:
    """A bare hostname or IP out of a plain string; anything with credentials, paths or spaces is refused."""
    if not isinstance(value, str) or not value or "@" in value or any(c.isspace() for c in value):
        return None
    host = re.sub(r"^[a-z][a-z0-9+.\-]*://", "", value.lower(), flags=re.I).split("/", 1)[0]
    host = re.sub(r":\d+$", "", host).rstrip(".")
    return host if HOST_RE.match(host) else None


def _dicts(items, g: Graph, where: str) -> list[dict]:
    out = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict):
            out.append(item)
        else:
            g.note("malformed_terraform_entry", where, f"expected an object, found {type(item).__name__}")
    return out


def _load(path: Path) -> tuple[dict, dict, str]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError(f"{path.name}: invalid JSON: {exc}") from exc
    if not isinstance(doc, dict) or not any(isinstance(doc.get(k), dict) for k in ("values", "planned_values")):
        raise ValueError(f"{path.name}: not `terraform show -json` output (expected `values` or `planned_values`)")
    block = doc["values"] if isinstance(doc.get("values"), dict) else doc["planned_values"]
    root = block.get("root_module")
    config = doc.get("configuration")
    config_root = config.get("root_module") if isinstance(config, dict) else None
    return (root if isinstance(root, dict) else {}), (config_root if isinstance(config_root, dict) else {}), \
        "values" if block is doc.get("values") else "planned_values"


class Reader:
    def __init__(self, g: Graph, resolver: Resolver, root_id: str, seen: dict[str, set[str]]):
        self.g, self.resolver, self.root_id, self.seen = g, resolver, root_id, seen
        self.by_key: dict[str, list[str]] = {}
        self.pending: list[tuple[str, str, str, str, str]] = []  # (element, address, module key, target, title)

    def walk(self, root: dict, file: str) -> None:
        stack = [(root, self.root_id, "")]
        while stack:
            module, eid, module_key = stack.pop()
            where = module.get("address") or "root_module"
            resources = sorted(_dicts(module.get("resources"), self.g, where), key=lambda r: str(r.get("address")))
            for res in resources:
                self.resource(res, eid, file, module_key)
            for child in _dicts(module.get("child_modules"), self.g, where):
                name, index = split_index(split_address(str(child.get("address") or "module.x"))[-1])
                cid = f"{eid}.{unique_id(ident(name + index), self.seen.setdefault(eid, set()))}"
                self.g.add(cid, "group", f"module.{name}{index}", SOURCE, technology="Terraform module")
                stack.append((child, cid, ".".join(strip_index(t) for t in split_address(str(child.get("address"))))))

    def resource(self, res: dict, parent: str, file: str, module_key: str) -> None:
        address = res.get("address")
        rtype, name = res.get("type"), res.get("name")
        if not (isinstance(address, str) and isinstance(rtype, str) and isinstance(name, str)):
            self.g.note("malformed_terraform_entry", str(address or "resource"), "needs address, type and name")
            return
        mode = res.get("mode")
        if mode == "data":
            return
        if mode != "managed":
            self.g.note("unknown_terraform_mode", address, f"mode {mode!r}")
            return
        eid = f"{parent}.{unique_id(ident(f'{rtype}_{name}'), self.seen.setdefault(parent, set()))}"
        index = f"[{json.dumps(res['index'])}]" if "index" in res else ""
        self.g.add(eid, kind_of(rtype), f"{rtype}.{name}{index}", SOURCE, technology=rtype,
                   metadata={"provider": provider_name(res.get("provider_name")), "address": address,
                             "mode": mode})
        key = resource_key(address)
        if key:
            self.by_key.setdefault(key, []).append(eid)
        self.register_hosts(res, eid)
        for dep in res.get("depends_on") if isinstance(res.get("depends_on"), list) else []:
            if isinstance(dep, str):
                self.pending.append((eid, address, module_key, dep, "depends_on"))

    def register_hosts(self, res: dict, eid: str) -> None:
        values = res.get("values") if isinstance(res.get("values"), dict) else {}
        sensitive = res.get("sensitive_values") if isinstance(res.get("sensitive_values"), dict) else {}
        for key in HOST_KEYS:
            if sensitive.get(key):
                continue
            host = host_of(values.get(key))
            if host:
                self.resolver.add_name(host, eid)

    def references(self, config_root: dict) -> None:
        stack = [(config_root, "")]
        while stack:
            module, module_key = stack.pop()
            for res in _dicts(module.get("resources"), self.g, "configuration"):
                if res.get("mode") != "managed" or not isinstance(res.get("address"), str):
                    continue
                local = resource_key(res["address"])
                if not local:
                    continue
                key = f"{module_key}.{local}" if module_key else local
                for ref in _refs(res.get("expressions")):
                    for eid in self.by_key.get(key, []):
                        self.pending.append((eid, f"{module_key}.{res['address']}" if module_key else res["address"],
                                             module_key, ref, "references"))
            calls = module.get("module_calls") if isinstance(module.get("module_calls"), dict) else {}
            for name, call in calls.items():
                sub = call.get("module") if isinstance(call, dict) else None
                if isinstance(sub, dict):
                    stack.append((sub, f"{module_key}.module.{name}" if module_key else f"module.{name}"))

    def link(self, file: str) -> None:
        for eid, address, module_key, target, title in self.pending:
            key = resource_key(target)
            if key is None:
                continue
            found = self.by_key.get(key) or (self.by_key.get(f"{module_key}.{key}") if module_key else None)
            if not found:
                self.g.note("unresolved_terraform_reference", eid, key)
                continue
            for dst in found:
                self.g.rel(eid, dst, "depends", title, SOURCE, evidence=f"{file}: {address}", verified="config")


def _refs(expressions) -> list[str]:
    """Every `references` string anywhere in an expressions tree (nested blocks are objects or lists)."""
    out, stack = [], [expressions]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            refs = node.get("references")
            if isinstance(refs, list):
                out.extend(r for r in refs if isinstance(r, str))
            stack.extend(v for k, v in node.items() if k != "references")
        elif isinstance(node, list):
            stack.extend(node)
    return out


def collect(cfg: Config, g: Graph, resolver: Resolver) -> int:
    spec = cfg.section("terraform", {})
    if not spec.get("state"):
        raise ValueError("terraform.state is required: a glob of `terraform show -json` files")
    files = cfg.glob(spec["state"])
    if not files:
        raise FileNotFoundError(f"no file matches {spec['state']}")
    root_id = str(spec.get("id") or "infra")
    before = len(g.elements) + len(g.relations)
    g.add(root_id, "platform", str(spec.get("title") or "Terraform"), SOURCE, technology="Terraform / OpenTofu")
    seen: dict[str, set[str]] = {}
    for path in files:
        root, config_root, _ = _load(path)
        reader = Reader(g, resolver, root_id, seen)
        reader.walk(root, path.name)
        reader.references(config_root)
        reader.link(path.name)
    return len(g.elements) + len(g.relations) - before
