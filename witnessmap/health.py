"""Health: did each scheduled job run when it should? Read from saved exports, like everything else.

  health:
    healthchecks: health/checks.json   # Healthchecks `GET /api/v3/checks/`: {"checks": [{name, slug, status, last_ping}]}
    runs: health/runs.json             # the plain format: [{job, last_run, ok}]
    names: {nightly-backup: lab.jobs.backup}   # check name or slug -> job element id
  jobs:
    lab.jobs.backup: {expect: 1d}      # `runs` only: late when the last run is older than this (30m, 6h, 1d, 1w)

Each job gets `health` (up, late, down, never or unknown) and `last_run` in its metadata, and the tags
`health_down` / `health_late`. Only the status and a date are read: ping URLs, which are secrets, are never touched.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

from .collectors import run_source
from .config import Config
from .model import Graph, ident

STATES = ("up", "late", "down", "never", "unknown")
HEALTHCHECKS_STATUS = {"up": "up", "grace": "late", "down": "down", "new": "never", "paused": "unknown"}
_UNITS = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}


def parse_duration(text) -> timedelta | None:
    match = re.fullmatch(r"\s*(\d+)\s*([mhdw])\s*", str(text or ""))
    return timedelta(**{_UNITS[match.group(2)]: int(match.group(1))}) if match else None


def parse_time(text) -> datetime | None:
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        stamp = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def _rows(text: str, key: str) -> list[dict]:
    doc = json.loads(text)
    rows = doc.get(key) if isinstance(doc, dict) else doc
    if not isinstance(rows, list):
        raise ValueError(f"expected a list (or a list under `{key}`)")
    return [row for row in rows if isinstance(row, dict)]


def _job_index(g: Graph, names: dict) -> dict[str, str]:
    """Every way an export may name a job -> its element id; a name two jobs share is left out."""
    jobs = [eid for eid, el in g.elements.items() if el["kind"] == "job"]
    index: dict[str, str | None] = {}
    for eid in jobs:
        for alias in {eid, eid.rsplit(".", 1)[-1], ident(g.elements[eid]["title"])}:
            index[alias] = eid if index.get(alias, eid) == eid else None
    index.update({ident(k): str(v) for k, v in names.items() if str(v) in g.elements})
    index.update({str(k): str(v) for k, v in names.items() if str(v) in g.elements})
    return {k: v for k, v in index.items() if v}


def _find(index: dict[str, str], *labels) -> str | None:
    for label in labels:
        if isinstance(label, str) and label:
            hit = index.get(label) or index.get(ident(label))
            if hit:
                return hit
    return None


def _set(g: Graph, eid: str, state: str, last_run: str) -> None:
    el = g.elements[eid]
    el["metadata"].update(health=state, **({"last_run": last_run} if last_run else {}))
    if state in ("down", "late") and f"health_{state}" not in el["tags"]:
        el["tags"].append(f"health_{state}")


def collect(cfg: Config, g: Graph, now: datetime | None = None) -> dict | None:
    """Counts per state over every job, or None when no health export is configured."""
    spec = cfg.section("health", {})
    if not (spec.get("healthchecks") or spec.get("runs")):
        return None
    now = now or datetime.now(timezone.utc)
    index = _job_index(g, spec.get("names") or {})
    jobs_cfg = cfg.section("jobs", {})

    def healthchecks() -> int:
        rows = _rows(cfg.resolve_path(str(spec["healthchecks"])).read_text(encoding="utf-8"), "checks")
        hits = 0
        for row in rows:
            eid = _find(index, row.get("slug"), row.get("name"))
            if eid is None:
                g.note("health_check_unmatched", ident(row.get("slug") or row.get("name") or "check"),
                       "no job has this name; add it to health.names")
                continue
            last = parse_time(row.get("last_ping"))
            _set(g, eid, HEALTHCHECKS_STATUS.get(str(row.get("status")), "unknown"), last.isoformat() if last else "")
            hits += 1
        return hits

    def runs() -> int:
        rows = _rows(cfg.resolve_path(str(spec["runs"])).read_text(encoding="utf-8"), "runs")
        hits = 0
        for row in rows:
            eid = _find(index, row.get("job"))
            if eid is None:
                g.note("health_check_unmatched", ident(row.get("job") or "run"), "no job has this name; add it to health.names")
                continue
            last = parse_time(row.get("last_run"))
            expect = parse_duration((jobs_cfg.get(eid) or {}).get("expect"))
            if row.get("ok") is False:
                state = "down"
            elif last is None:
                state = "never"
            elif expect and now - last > expect:
                state = "late"
            else:
                state = "up"
            _set(g, eid, state, last.isoformat() if last else "")
            hits += 1
        return hits

    if spec.get("healthchecks"):
        run_source(cfg, g, "health:healthchecks", healthchecks)
    if spec.get("runs"):
        run_source(cfg, g, "health:runs", runs)
    counts = dict.fromkeys(STATES, 0)
    for el in g.elements.values():
        if el["kind"] == "job" and "stopped" not in el["tags"]:
            state = el["metadata"].setdefault("health", "unknown")
            counts[state if state in counts else "unknown"] += 1
    return counts
