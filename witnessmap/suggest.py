"""Turn open drift into concrete edits to witnessmap.yaml.

Deterministic first: for every open drift entry this module says what to change, quoting the evidence the run
already has. A person or an agent applies the edit; the next `witnessmap generate --strict` decides whether it was
right. Nothing here writes to the config.

Each suggestion: kind, item, detail, action (one sentence), yaml (a snippet to add, change or remove, or ""),
choice ("exact" when there is one right edit, "choose" when a person must pick between the alternatives).
"""
from __future__ import annotations

import re

from .model import open_drift

_PAIR = re.compile(r"^(\S+) -> (\S+)$")
_SHOWN = re.compile(r"the code shows (\w+)")


def _accept(kind: str, item: str) -> str:
    return f"accepted_drift:\n  - {{kind: {kind}, item: {_quote(item)}, reason: \"<why this is fine>\"}}"


def _quote(text: str) -> str:
    return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _pair(item: str) -> tuple[str, str]:
    match = _PAIR.match(item)
    return (match.group(1), match.group(2)) if match else (item, "")


def _flat(text) -> str:
    """One line, whatever the model holds: a newline inside an item could otherwise forge YAML or a whole entry."""
    return re.sub(r"[\x00-\x1f\x7f\u2028\u2029]+", " ", str(text)).strip()


def _one(entry: dict) -> tuple[str, str, str]:
    kind, item, detail = entry["kind"], entry["item"], entry["detail"]
    src, dst = _pair(item)
    if kind == "kind_contradicted":
        shown = _SHOWN.search(detail)
        if shown:
            return (f"Change the kind of this touch to `{shown.group(1)}`: that is what the code does.",
                    f"jobs:\n  {src}:\n    touches:\n      - {{to: {dst}, kind: {shown.group(1)}}}", "exact")
    if kind == "touches_candidate":
        return ("The code reaches this target and the config does not say so. Declare it, or ignore it with a reason.",
                f"jobs:\n  {src}:\n    touches:\n      - {{to: {dst}, kind: calls}}\n"
                f"    # or: touches_ignore: [{{to: {dst}, reason: \"<why it does not count>\"}}]", "choose")
    if kind == "attest_now_proven":
        return ("The code now shows this relation. Remove the `attest` from the touch: it is a fact.",
                f"jobs:\n  {src}:\n    touches:\n      - {{to: {dst}, kind: <unchanged>}}   # attest removed", "exact")
    if kind == "touches_unverified":
        return ("Nothing in the job's code shows this. Add a hint or a path_map so the verifier can see it, attest it "
                "with a reason, or delete the touch if it is no longer true.",
                f"jobs:\n  {src}:\n    touches:\n      - {{to: {dst}, kind: <unchanged>, attest: \"<how you know>\"}}", "choose")
    if kind == "job_without_touches":
        return ("Nobody documented this job. List what it touches, or state that it touches nothing.",
                f"jobs:\n  {item}:\n    touches: []", "choose")
    if kind == "job_config_unmatched":
        return ("The config describes a job no source found. Fix its id or remove the entry.", f"jobs:\n  # remove: {_quote(item)}", "choose")
    if kind == "observed_unmodeled":
        return ("Traffic was seen that no source explains. State the relation (it is then confirmed by the runtime "
                "export), or accept it with a reason.",
                f"relations:\n  - {{from: {src}, to: {dst}, kind: calls, title: \"<what it is for>\"}}", "choose")
    if kind == "observed_unresolved":
        return ("A runtime export names something no element owns. Map the name to an element, declare an external, "
                "or ignore it if it is not part of the system.",
                f"runtime:\n  names: {{{_quote(item)}: <element id>}}\n  # or: ignore: [{_quote(item)}]", "choose")
    if kind == "relation_silent":
        return ("The caller is instrumented and never made this call in the window. Remove the relation if it is dead, "
                "or accept it with a reason (for example a monthly job).", _accept(kind, item), "choose")
    if kind in ("unresolved_url", "unresolved_env_url", "unresolved_upstream", "unresolved_backend"):
        host = (dst or detail).split(" ", 1)[0]
        return ("No element owns this host. Point it at an element, or declare the external system it belongs to.",
                f"endpoints: {{{_quote(host)}: <element id>}}\n# or: externals: {{<name>: {{title: <Title>, domains: [{_quote(host)}]}}}}",
                "choose")
    if kind == "accepted_drift_stale":
        return ("This accepted entry matches nothing any more. Remove it from accepted_drift.",
                f"accepted_drift:\n  # remove: {_quote(item)}", "exact")
    if kind in ("accepted_without_reason", "missing_reason"):
        return ("Every accepted or ignored entry needs a reason. Add one.", "", "exact")
    if kind == "health_check_unmatched":
        return ("A health export names a check no job has. Map it to its job.", f"health:\n  names: {{{_quote(item)}: <job element id>}}", "choose")
    if kind == "job_code_not_found":
        return ("The job's command reaches no readable file. Map its runtime path to your local copy, or skip "
                "verification with a reason.", f"hosts:\n  <host>:\n    path_map: {{<runtime path>: <local dir>}}\n"
                f"# or: jobs: {{{item}: {{verify_skip: \"<why its code cannot be read>\"}}}}", "choose")
    return ("Look at the source this came from; once understood, accept it with a reason.", _accept(kind, item), "choose")


def suggestions(model: dict) -> list[dict]:
    out = []
    for raw in open_drift(model):
        entry = {key: _flat(raw.get(key, "")) for key in ("kind", "item", "detail")}
        action, snippet, choice = _one(entry)
        out.append({**entry, "action": action, "yaml": snippet, "choice": choice})
    return out


def as_text(items: list[dict]) -> str:
    if not items:
        return "no open drift: nothing to suggest\n"
    blocks = []
    for s in items:
        detail = f"\n  evidence: {s['detail']}" if s["detail"] else ""
        snippet = "\n" + "\n".join(f"    {line}" for line in s["yaml"].splitlines()) if s["yaml"] else ""
        blocks.append(f"{s['kind']}  {s['item']}{detail}\n  {'do' if s['choice'] == 'exact' else 'decide'}: {s['action']}{snippet}")
    return "\n\n".join(blocks) + "\n"
