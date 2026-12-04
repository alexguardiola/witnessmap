"""Power Platform resource inventory (Azure Resource Graph style) -> environments, flows, apps, agents, connectors.

Input pages are what `pac resource-query query-resources` or `POST .../resourcequery/resources/query` return:
`{"data": [...], "totalRecords": n, "skipToken": ...}`, or a plain list of records.

Only resource names, types, environments, connectors and operations are read. Person fields (owners, authors,
creators, modifiers, emails) are never touched, so they cannot reach the model.
Built-in actions (HTTP, control, data operations) are not in the inventory, so calls made through them are
invisible here; the root element says so.
"""
from __future__ import annotations

import json
from pathlib import Path

from ..config import Config
from ..model import Graph, ident
from . import unique_id

SOURCE = "powerplatform"
ROOT = "powerplatform"
CONNECTORS = f"{ROOT}.connectors"
ENV_TYPE = "microsoft.powerplatform/environments"
CATALOG_TYPE = "microsoft.powerplatformconnector/connectors"
FLOW_TYPES = {"microsoft.powerautomate/cloudflows": "cloud flow", "microsoft.powerautomate/agentflows": "agent flow",
              "microsoft.powerautomate/m365agentflows": "workflow agent flow"}
APP_LABELS = {"canvasapps": "canvas app", "modeldrivenapps": "model-driven app", "codeapps": "code app"}
AGENT_TYPES = {"microsoft.copilotstudio/agents": "Copilot Studio agent"}
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
LIMITATION = ("Built-in actions (HTTP, control, data operations) are not in the inventory; calls made through them "
              "are not in this map. Read the flow definitions to see them.")


def _page(path: Path) -> tuple[list[dict], int]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError(f"{path.name}: invalid JSON: {exc}") from exc
    if isinstance(doc, dict) and isinstance(doc.get("data"), list):
        return doc["data"], int(doc.get("totalRecords") or 0)
    if isinstance(doc, list):
        return doc, 0
    raise ValueError(f"{path.name}: not an inventory page (expected a list or an object with `data`)")


def _read(cfg: Config, pattern: str) -> tuple[list[dict], int]:
    files = cfg.glob(pattern)
    if not files:
        raise FileNotFoundError(f"no file matches {pattern}")
    records, total, seen = [], 0, set()
    for path in files:
        page, page_total = _page(path)
        total = max(total, page_total)
        for record in page:
            if not isinstance(record, dict):
                raise ValueError(f"{path.name}: records must be objects")
            key = (str(record.get("type", "")).strip().lower(), str(record.get("name", "")).lower())
            if key not in seen:
                seen.add(key)
                records.append(record)
    return records, total


def connector_key(connector_id) -> str:
    key = str(connector_id or "").rsplit("/", 1)[-1].lower()
    return key[len("shared_"):] if key.startswith("shared_") else key


def _props(record: dict) -> dict:
    props = record.get("properties")
    return props if isinstance(props, dict) else {}


def _operation_ids(connector: dict) -> list[str]:
    ids = []
    for op in connector.get("operations") or []:
        op_id = op.get("operationId") if isinstance(op, dict) else op
        if op_id:
            ids.append(str(op_id))
    return ids


def _kind_of(rtype: str) -> tuple[str, str, str] | None:
    """(element kind, technology label, area tag) for a type that becomes an element."""
    if rtype in FLOW_TYPES:
        return "workflow", FLOW_TYPES[rtype], "area_power_automate"
    if rtype in AGENT_TYPES:
        return "agent", AGENT_TYPES[rtype], "area_copilot_studio"
    if rtype.startswith("microsoft.powerapps/") and rtype.endswith("apps"):
        return "service", APP_LABELS.get(rtype.split("/", 1)[1], "app"), "area_power_apps"
    return None


def collect(cfg: Config, g: Graph) -> int:
    spec = cfg.section("powerplatform", {})
    if not spec.get("inventory"):
        raise ValueError("powerplatform.inventory is required: a glob of inventory pages")
    records, total = _read(cfg, spec["inventory"])
    catalog_records = _read(cfg, spec["connectors"])[0] if spec.get("connectors") else []

    if total and len(records) < total:
        g.note("inventory_truncated", ROOT, f"{len(records)} of {total} records; export every page (follow skipToken)")
    g.add(ROOT, "platform", "Power Platform", SOURCE, description=LIMITATION)
    g.add(CONNECTORS, "group", "Connectors", SOURCE)

    catalog: dict[str, dict] = {}
    for r in records + catalog_records:
        if str(r.get("type", "")).strip().lower() == CATALOG_TYPE:
            props = _props(r)
            catalog[connector_key(props.get("connectorId") or r.get("name"))] = props

    envs: dict[str, str] = {}
    seen_envs: set[str] = set()
    env_records = sorted((r for r in records if str(r.get("type", "")).strip().lower() == ENV_TYPE),
                         key=lambda r: str(r.get("name", "")).lower())
    for r in env_records:
        props = _props(r)
        eid = f"{ROOT}.{unique_id('env_' + ident(props.get('displayName') or r.get('name')), seen_envs)}"
        envs[str(r.get("name", "")).lower()] = eid
        env_type = props.get("environmentType")
        g.add(eid, "platform", str(props.get("displayName") or r.get("name")), SOURCE,
              technology="Power Platform environment", tags=[ident(env_type)] if env_type else [],
              metadata={"region": r.get("location"), "managed": props.get("isManaged")})

    used: set[str] = set()
    unknown_methods: dict[str, set[str]] = {}
    seen_ids: dict[str, set[str]] = {}
    count = 0
    for r in sorted(records, key=lambda r: (str(r.get("type", "")).lower(), str(r.get("name", "")).lower())):
        rtype = str(r.get("type", "")).strip().lower()
        if rtype in (ENV_TYPE, CATALOG_TYPE):
            continue
        kind = _kind_of(rtype)
        if kind is None:
            g.note("unknown_resource_type", rtype or "no type", "not modelled by this collector")
            continue
        props = _props(r)
        env = envs.get(str(props.get("environmentId") or "").lower())
        parent = env or f"{ROOT}.env_unknown"
        label = str(props.get("displayName") or r.get("name"))
        eid = f"{parent}.{unique_id(ident(label), seen_ids.setdefault(parent, set()))}"
        element_kind, technology, area = kind
        trigger = connector_key(props.get("trigger")) if rtype in FLOW_TYPES else ""
        g.add(eid, element_kind, label, SOURCE, technology=technology, tags=[area],
              metadata={"resource_type": rtype, "trigger": props.get("trigger") if rtype in FLOW_TYPES else None,
                        "trigger_operation": props.get("triggerOperation") if rtype in FLOW_TYPES else None})
        if env is None:
            g.add(parent, "platform", "Unknown environment", SOURCE)
            g.note("resource_without_environment", eid, "its environment is not in the inventory")
        count += 1
        for used_connector in props.get("powerPlatformConnectors") or []:
            if isinstance(used_connector, dict):
                _connector_relations(g, eid, label, used_connector, catalog, used, unknown_methods)
        if trigger and (trigger in used or trigger in catalog):
            used.add(trigger)
            g.rel(f"{CONNECTORS}.{ident(trigger)}", eid, "calls", f"trigger: {props.get('triggerOperation') or '?'}",
                  SOURCE, evidence=f"inventory: trigger of {label}", verified="config")

    for key in sorted(used):
        info = catalog.get(key, {})
        g.add(f"{CONNECTORS}.{ident(key)}", "external", str(info.get("displayName") or key), SOURCE,
              technology="Power Platform connector",
              tags=[f"tier_{ident(info['tier'])}"] if info.get("tier") else [],
              metadata={"tier": info.get("tier"), "deprecated": info.get("isDeprecated")})
    for key, ops in sorted(unknown_methods.items()):
        g.note("connector_methods_unknown", f"{CONNECTORS}.{ident(key)}",
               "the catalog has no method for: " + ", ".join(sorted(ops)))
    return count


def _connector_relations(g: Graph, eid: str, label: str, used_connector: dict, catalog: dict[str, dict],
                         used: set[str], unknown_methods: dict[str, set[str]]) -> None:
    key = connector_key(used_connector.get("connectorId"))
    used.add(key)
    methods = {str(op.get("operationId")): str(op.get("method", "")).upper()
               for op in catalog.get(key, {}).get("operations") or [] if isinstance(op, dict)}
    target = f"{CONNECTORS}.{ident(key)}"
    if not _operation_ids(used_connector):
        # Documented by Microsoft: tabular connectors bound as data sources report an empty operations list.
        g.rel(eid, target, "calls", "operations not reported", SOURCE, evidence=f"inventory: connectors of {label}",
              verified="config")
        g.note("connector_operations_not_reported", f"{eid} -> {target}",
               "the inventory lists no operations for this connector, so reads and writes cannot be told apart")
        return
    groups: dict[str, list[str]] = {}
    for op in _operation_ids(used_connector):
        method = methods.get(op)
        kind = "writes" if method in WRITE_METHODS else "reads" if method == "GET" else "calls"
        if kind == "calls":
            unknown_methods.setdefault(key, set()).add(op)
        groups.setdefault(kind, []).append(op)
    for kind, ops in groups.items():
        title = ", ".join(ops[:4]) + (" …" if len(ops) > 4 else "")
        g.rel(eid, target, kind, title, SOURCE,
              evidence=f"inventory: connectors of {label}", verified="config")
