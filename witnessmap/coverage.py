"""Coverage and blind spots: how much of the map is fact, and what this run could not see.

A map that hides its gaps is a promise. Every run therefore writes two things into model.json:

  coverage     relations per trust level and the share that are facts; when runtime exports are configured, the
               share of observed traffic the map explains and how many modelled relations stayed silent; health counts
  blind_spots  what no source could show: failed inputs, services nothing reports on, proxies whose routes were not
               read, jobs whose code was not read, resource types with no collector

Drift is something the run saw and could not place. A blind spot is something it could not see at all.
"""
from __future__ import annotations

from .config import Config
from .model import FACTS, Graph, base_coverage, is_within
from .runtime import Stats

CALLER_KINDS = {"service", "agent"}
RUNTIME_KINDS = {"service", "agent", "datastore", "proxy", "llmgateway", "mcp"}
UNMAPPED_DRIFT = ("unknown_resource_type", "unknown_manifest_kind")
UNREAD_CODE_DRIFT = ("job_code_not_found",)


def _declared_only(el: dict) -> bool:
    """Infrastructure resources that are not workloads (a security group, a DNS zone): they make no calls."""
    return el["source"].startswith("terraform") and el["kind"] == "service"


def compute(cfg: Config, g: Graph, runtime: Stats | None, health: dict | None) -> None:
    """Fill `g.coverage` and `g.blind_spots`. Call it after finalize, so it counts what will be published."""
    failed = sorted(name for name, info in g.sources.items() if not info.get("ok"))
    g.coverage = {**base_coverage(g), "runtime": runtime.to_json() if runtime else None, "health": health}
    for name in failed:
        g.blind("source_failed", name, "this input could not be read; whatever it describes is missing from the map")

    live = {eid: el for eid, el in g.elements.items() if "stopped" not in el["tags"]}
    outgoing_facts = {r["from"] for r in g.relations if r["verified"] in FACTS}
    if runtime is None:
        g.blind("no_runtime_evidence", cfg.project,
                "no runtime export is configured: every relation is a statement about files, not about traffic")
    else:
        for eid, el in sorted(live.items()):
            if el["kind"] in RUNTIME_KINDS and not _declared_only(el) \
                    and not any(is_within(seen, eid) for seen in runtime.seen_elements):
                g.blind("not_seen_at_runtime", eid, "no runtime export mentions it, so its traffic is unknown")
        if runtime.unresolved:
            g.blind("runtime_names_unresolved", cfg.project,
                    f"{runtime.unresolved} observed edges name something no element owns (see observed_unresolved drift)")

    callers = runtime.callers if runtime else set()
    for eid, el in sorted(live.items()):
        if el["kind"] in CALLER_KINDS and not _declared_only(el) and not any(is_within(src, eid) for src in outgoing_facts) \
                and not any(is_within(eid, c) for c in callers):
            g.blind("calls_unknown", eid, "its own code is not read and nothing observed it: what it calls is unknown")
        if el["kind"] == "proxy" and not any(r["from"] == eid and r["kind"] == "routes" and r["verified"] in FACTS
                                             for r in g.relations):
            g.blind("proxy_routes_unread", eid, "a reverse proxy with no routes read from its configuration "
                    "(if it only serves files, name the real one with `proxy:` on its host)")

    skipped = {job for job, spec in cfg.section("jobs", {}).items() if (spec or {}).get("verify_skip")}
    unread = skipped | {d["item"] for d in g.drift if d["kind"] in UNREAD_CODE_DRIFT}
    for job in sorted(unread & set(g.elements)):
        g.blind("job_code_unread", job, "the code this job runs was not read; its relations are taken on trust")
    for d in g.drift:
        if d["kind"] in UNMAPPED_DRIFT:
            g.blind("resource_type_unmapped", d["item"], "this resource type has no collector yet")
    if health is None and any(el["kind"] == "job" for el in live.values()):
        g.blind("no_health_evidence", cfg.project, "no run history is configured: the map cannot say whether jobs ran")
