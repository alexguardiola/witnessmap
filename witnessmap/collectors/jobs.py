"""Scheduled jobs from a crontab file and a directory of systemd timers.

The collector only finds the jobs and the commands they run; the verifier reads that code and creates the
`touches` relations.
"""
from __future__ import annotations

import re
import shlex
from pathlib import Path

from ..config import Config
from ..model import Graph, Job, ident
from . import unique_id

CRON_MACROS = {"@reboot", "@yearly", "@annually", "@monthly", "@weekly", "@daily", "@midnight", "@hourly"}
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\s*=")
LEADING_CD = re.compile(r"^\s*(?:cd\s+\S+\s*&&\s*)+")
SCRIPT = re.compile(r"\.(?:sh|py)$")
EXEC_PREFIX = "-@+!:"
SHELLS = {"bash", "sh", "zsh", "dash"}
FLAG_VALUE = re.compile(r"^[A-Z0-9]+$")  # the value of a runner's flag: a signal name or a number (`timeout -s KILL`)
# Commands that only run another command. `flock` and `sudo` take arguments of their own and are left alone.
RUNNERS = {"bash", "sh", "zsh", "dash", "env", "nice", "ionice", "timeout", "nohup", "time", "exec", "command", "chronic"}
RUNNER_ARG = re.compile(r"^(?:-.*|\d+(?:\.\d+)?[smhd]?)$")
PROGRAM_DIRS = {"bin", "sbin", "scripts"}
REDIRECT = re.compile(r"^\d*[<>]")


def job_name(command: str) -> str:
    """First .sh/.py script stem, else the last part of a `-m module`, else the first word that is a command.

    `wrapper label -- command` and `sh -c 'command'` are named after the command: the wrapper is how it runs,
    not what runs.
    """
    inner = _shell_c(command)
    if inner:
        return job_name(inner)
    tokens = [t.strip("'\"") for t in LEADING_CD.sub("", command).split()]
    tokens = [t for t in tokens if t]
    if "--" in tokens and Path(tokens[0]).name not in RUNNERS:
        wrapped = tokens[tokens.index("--") + 1:]
        if wrapped and "/" in tokens[0] and not REDIRECT.match(wrapped[0]) and _is_command(wrapped):
            tokens = wrapped
    for token in tokens:
        if SCRIPT.search(token):
            return Path(token).stem
    for flag, module in zip(tokens, tokens[1:]):
        if flag == "-m":
            return module.rsplit(".", 1)[-1]
    words = [t for t in tokens if not ASSIGNMENT.match(t)]
    for before, token in zip([""] + words, words):
        if Path(token).name in RUNNERS or RUNNER_ARG.match(token) or (before.startswith("-") and FLAG_VALUE.match(token)):
            continue
        return Path(token).name
    return Path(words[0]).name if words and not words[0].startswith("-") else "job"


def _shell_c(command: str) -> str:
    """The script of `sh -c '<script>'`, or "" when the command is not that."""
    try:
        tokens = shlex.split(LEADING_CD.sub("", command))
    except ValueError:
        return ""
    for shell, flag, script in zip(tokens, tokens[1:], tokens[2:]):
        if Path(shell).name in SHELLS and flag == "-c":
            return script if script.strip() and script != command else ""
    return ""


def _is_command(tokens: list[str]) -> bool:
    """What follows `--` is a command when it starts with a program, not with the operands of the first one
    (`rsync -a -- /data /backup`). Only a guess from the shape: a path under a bin or scripts directory, a script,
    a relative path, a runner, or a single word."""
    first = tokens[0]
    if first.startswith("-"):
        return False
    if Path(first).name in RUNNERS or first.startswith(("./", "~/", "$")) or SCRIPT.search(first) or "-m" in tokens:
        return True
    return len(tokens) == 1 or bool(set(Path(first).parts[:-1]) & PROGRAM_DIRS)


def _add_job(cfg: Config, g: Graph, host: str, spec: dict, seen: set[str], name: str, trigger: str,
             schedule: str, commands: list[str], source: str) -> Job:
    eid = f"{host}.jobs.{unique_id(ident(name), seen)}"
    entry = cfg.section("jobs", {}).get(eid) or {}
    tags = [f"area_{ident(entry['area'])}"] if entry.get("area") else []
    g.add(eid, "job", name, source, description=entry.get("description") or "",
          technology="cron" if trigger == "cron" else "systemd timer", tags=tags,
          metadata={"trigger": trigger, "schedule": schedule})
    if "touches" not in entry:
        g.note("job_without_touches", eid, "no `touches` declared; write `touches: []` for a job that touches nothing")
    path_map = {str(k): str(cfg.resolve_path(str(v))) for k, v in (spec.get("path_map") or {}).items()}
    return Job(eid, host, name, trigger, schedule, commands, True,
               str(cfg.resolve_path(spec.get("code_root") or ".")), path_map, cfg.source_files)


def read_crontab(cfg: Config, g: Graph, host: str, spec: dict, seen: set[str]) -> list[Job]:
    found = []
    text = cfg.resolve_path(spec["crontab"]).read_text(encoding="utf-8")
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#") or ASSIGNMENT.match(line):
            continue
        if line.startswith("@"):
            parts = line.split(None, 1)
            schedule, command = parts[0], parts[1] if len(parts) > 1 else ""
            valid = schedule in CRON_MACROS
        else:
            parts = line.split(None, 5)
            schedule, command = " ".join(parts[:5]), parts[5] if len(parts) > 5 else ""
            valid = len(parts) > 5
        if not valid or not command.strip():
            g.note("unparsed_cron_line", f"cron:{host}:{number}", "not a cron entry")
            continue
        found.append(_add_job(cfg, g, host, spec, seen, job_name(command), "cron", schedule, [command.strip()],
                              f"cron:{host}"))
    return found


def parse_unit(text: str) -> dict[str, list[tuple[str, str]]]:
    """Sections of a systemd unit as ordered (key, value) pairs; repeated keys and `\\` continuations are kept."""
    sections: dict[str, list[tuple[str, str]]] = {}
    current = None
    pending = ""
    for raw in text.splitlines():
        line = pending + raw.strip()
        pending = ""
        if line.endswith("\\"):
            pending = line[:-1].rstrip() + " "
            continue
        if not line or line[0] in "#;":
            continue
        if line.startswith("[") and line.endswith("]"):
            current = sections.setdefault(line[1:-1], [])
        elif current is not None and "=" in line:
            key, value = line.split("=", 1)
            current.append((key.strip(), value.strip()))
    return sections


def _values(unit: dict, section: str, key: str) -> list[str]:
    return [v for k, v in unit.get(section, []) if k == key]


def _exec_start(unit: dict) -> list[str]:
    commands: list[str] = []
    for value in _values(unit, "Service", "ExecStart"):
        if not value:  # an empty assignment resets the list
            commands = []
            continue
        commands.append(value.lstrip(EXEC_PREFIX).strip())
    return commands


def _timer_schedule(timer: dict) -> str:
    parts = _values(timer, "Timer", "OnCalendar")
    parts += [f"boot+{v}" for v in _values(timer, "Timer", "OnBootSec")]
    parts += [f"every {v}" for v in _values(timer, "Timer", "OnUnitActiveSec")]
    return " | ".join(parts)


def read_systemd(cfg: Config, g: Graph, host: str, spec: dict, seen: set[str]) -> list[Job]:
    directory = cfg.resolve_path(spec["systemd"])
    if not directory.is_dir():
        raise FileNotFoundError(f"systemd directory not found: {spec['systemd']}")
    found = []
    for timer_path in sorted(directory.glob("*.timer")):
        timer = parse_unit(cfg.inside(timer_path).read_text(encoding="utf-8"))
        service_name = (_values(timer, "Timer", "Unit") or [f"{timer_path.stem}.service"])[0]
        service_path = directory / service_name
        commands: list[str] = []
        if service_path.is_file():
            commands = _exec_start(parse_unit(cfg.inside(service_path).read_text(encoding="utf-8")))
        job = _add_job(cfg, g, host, spec, seen, timer_path.stem, "timer", _timer_schedule(timer), commands,
                       f"systemd:{host}")
        if not service_path.is_file():
            g.note("timer_without_service", job.id, f"{service_name} not found next to the timer")
        found.append(job)
    return found


def note_unmatched_config(cfg: Config, g: Graph, produced: set[str]) -> None:
    """A `jobs:` entry no cron line or timer produced is a stale or mistyped id, not something to ignore."""
    for job_id in cfg.section("jobs", {}):
        if job_id not in produced:
            g.note("job_config_unmatched", job_id, "no cron entry or timer produced this job")
