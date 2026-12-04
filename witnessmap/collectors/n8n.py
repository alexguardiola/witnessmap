"""n8n workflow exports: one element per workflow, the calls its nodes make, and its webhook paths.

Webhook paths are secrets in practice, so they only live in the in-memory `webhooks` table (path -> workflow
id) that lets other sources point at the exact workflow; they never reach the model.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from ..config import Config
from ..model import Graph, ident, is_within
from ..redact import redact
from ..resolve import Resolver, urls_in
from . import unique_id

WEBHOOK_URL = re.compile(r"^/webhook(?:-test|-waiting)?/(.+?)/*$")
LLM_PATH = re.compile(r"(?:^|/)(?:chat/completions|completions|embeddings|api/chat|api/generate|v1/messages)/?$")
ENV_NAME = re.compile(r"\$env\.(\w+)|\$env\[['\"](\w+)['\"]\]")
SCHEDULE_NODES = ("scheduletrigger", "cron")
TELEGRAM_HOST = "api.telegram.org"


def webhook_target(url: str, webhooks: dict[str, str]) -> str | None:
    """The workflow whose webhook path this URL ends with, if a known one."""
    try:
        match = WEBHOOK_URL.match(urlsplit(url).path)
    except ValueError:
        return None
    return webhooks.get(match.group(1)) if match else None


def _strings(value, key: str = ""):
    """(key, string) for every string below `value`, skipping any `credentials` subtree."""
    if isinstance(value, dict):
        for k, v in value.items():
            if str(k).lower() != "credentials":
                yield from _strings(v, str(k))
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v, key)
    elif isinstance(value, str):
        yield key, value


def _node_type(node: dict) -> str:
    return str(node.get("type") or "").rsplit(".", 1)[-1]


def _schedule(node: dict) -> str:
    params = node.get("parameters") or {}
    out = []
    for item in (params.get("rule") or {}).get("interval") or []:
        field_ = item.get("field")
        if field_ == "cronExpression":
            out.append(str(item.get("expression") or "cron"))
        elif field_:
            out.append(f"every {item.get(f'{field_}Interval', 1)} {field_}")
    for item in (params.get("triggerTimes") or {}).get("item") or []:
        mode = item.get("mode")
        if mode == "custom":
            out.append(str(item.get("cronExpression") or "cron"))
        elif mode == "everyX":
            out.append(f"every {item.get('value', 1)} {item.get('unit', '')}".strip())
        elif mode:
            out.append(str(mode))
    return "; ".join(out) or "scheduled"


@dataclass
class Workflow:
    element_id: str
    file: str
    data: dict
    nodes: list[dict] = field(default_factory=list)  # enabled nodes only


def _load(files) -> list[tuple[str, dict]]:
    found = []
    for path in files:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError(f"{path.name}: invalid JSON: {exc}") from exc
        items = doc.get("data") if isinstance(doc, dict) and isinstance(doc.get("data"), list) else doc
        for wf in items if isinstance(items, list) else [items]:
            if not (isinstance(wf, dict) and isinstance(wf.get("nodes"), list)):
                raise ValueError(f"{path.name}: not a workflow export (no `nodes` list)")
            found.append((path.name, wf))
    return found


def collect(cfg: Config, g: Graph, resolver: Resolver, webhooks: dict[str, str]) -> int:
    """Read every export first (a broken file fails the whole source), then build elements, then relations."""
    spec = cfg.section("n8n", {})
    service = spec.get("service")
    if not service:
        raise ValueError("n8n.service is required: the element id of the n8n service")
    patterns = spec.get("exports") or []
    files = sorted({p for pattern in ([patterns] if isinstance(patterns, str) else patterns) for p in cfg.glob(pattern)})
    if not files:
        raise FileNotFoundError(f"no workflow export matches n8n.exports: {patterns}")
    loaded = _load(files)

    workflows: list[Workflow] = []
    seen: set[str] = set()
    by_id: dict[str, str] = {}
    by_name: dict[str, str] = {}
    for filename, wf in loaded:
        name = str(wf.get("name") or wf.get("id") or "workflow")
        eid = f"{service}.{unique_id(ident(name), seen)}"
        nodes = [n for n in wf["nodes"] if isinstance(n, dict) and not n.get("disabled")]
        triggers = sorted({_node_type(n) for n in nodes
                           if "trigger" in _node_type(n).lower() or _node_type(n) in ("webhook", "cron")})
        schedules = [_schedule(n) for n in nodes if _node_type(n).lower() in SCHEDULE_NODES]
        stopped = "active" in wf and not wf["active"]
        g.add(eid, "workflow", name, "n8n", technology="n8n workflow", tags=["stopped"] if stopped else [],
              metadata={"workflow_id": str(wf["id"]) if wf.get("id") is not None else None,
                        "active": bool(wf["active"]) if "active" in wf else None,
                        "triggers": ", ".join(triggers) or None, "schedule": "; ".join(schedules) or None})
        if wf.get("id") is not None:
            by_id[str(wf["id"])] = eid
        by_name.setdefault(name.lower(), eid)
        for node in nodes:
            if _node_type(node) == "webhook":
                path = str((node.get("parameters") or {}).get("path") or "").strip("/")
                if not path:
                    continue
                if path in webhooks and webhooks[path] != eid:
                    g.note("duplicate_webhook_path", eid, f"same webhook path as {webhooks[path]}")
                else:
                    webhooks[path] = eid
        workflows.append(Workflow(eid, filename, wf, nodes))

    for wf in workflows:
        _relations(g, resolver, wf, service, webhooks, by_id, by_name)
    return len(workflows)


def _relations(g: Graph, resolver: Resolver, wf: Workflow, service: str, webhooks: dict[str, str],
               by_id: dict[str, str], by_name: dict[str, str]) -> None:
    eid = wf.element_id
    for node in wf.nodes:
        label = str(node.get("name") or node.get("type"))
        evidence = redact(f"n8n export {wf.file}: node {label}")
        kind = _node_type(node)
        params = node.get("parameters") or {}
        if kind == "telegram":
            target = resolver.host(TELEGRAM_HOST)
            if target:
                g.rel(eid, target, "notifies", "Telegram", "n8n", evidence=evidence)
            else:
                g.note("unresolved_url", eid, TELEGRAM_HOST)
        if kind == "executeWorkflow":
            _sub_workflow(g, wf, node, params, evidence, by_id, by_name)
        for key, value in _strings(params):
            urls = urls_in(value)
            if not urls and key.lower() == "url" and value.lstrip("=").lstrip().startswith("{{"):
                env = ENV_NAME.search(value)
                g.note("unresolved_env_url", f"{eid}.{ident(label)}", (env.group(1) or env.group(2)) if env else "expression")
            for url in urls:
                _url_relation(g, resolver, wf, url, evidence, service, webhooks, label)


def _sub_workflow(g: Graph, wf: Workflow, node: dict, params: dict, evidence: str,
                  by_id: dict[str, str], by_name: dict[str, str]) -> None:
    ref = params.get("workflowId")
    candidates = [ref.get("value"), ref.get("cachedResultName")] if isinstance(ref, dict) else [ref]
    candidates = [str(c) for c in candidates if c not in (None, "")]
    for c in candidates:
        target = by_id.get(c) or by_name.get(c.lower())
        if target:
            g.rel(wf.element_id, target, "calls", "sub-workflow", "n8n", evidence=evidence)
            return
    g.note("unresolved_workflow", wf.element_id, candidates[0] if candidates else "no workflow reference")


def _url_relation(g: Graph, resolver: Resolver, wf: Workflow, url: str, evidence: str, service: str,
                  webhooks: dict[str, str], label: str) -> None:
    eid = wf.element_id
    try:
        target, hostport = resolver.url(url)
    except ValueError:
        g.note("unresolved_url", eid, "unparseable URL")
        return
    if "{" in hostport:
        g.note("unresolved_env_url", f"{eid}.{ident(label)}", "expression in the host")
        return
    workflow = webhook_target(url, webhooks)
    if workflow and (target is None or target == service):
        g.rel(eid, workflow, "calls", "HTTP", "n8n", evidence=evidence)
    elif target is None:
        g.note("unresolved_url", eid, hostport or "no host")
    elif not is_within(target, service):
        is_llm = LLM_PATH.search(urlsplit(url).path.lower()) and "llm" in g.elements.get(target, {}).get("tags", [])
        g.rel(eid, target, "llm" if is_llm else "calls", "model call" if is_llm else "HTTP", "n8n", evidence=evidence)
