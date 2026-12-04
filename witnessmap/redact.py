"""Evidence lines are quoted code: strip anything that could be a secret before it reaches the model."""
from __future__ import annotations

import re

_RULES = [
    (re.compile(r"(https?://)[^/@\s'\"]+@"), r"\1…@"),
    (re.compile(r"(https?://[^\s'\"?#]+)[?#][^\s'\"]*"), r"\1?…"),
    (re.compile(r"/webhook(-test)?/[^\s'\"?#]+"), r"/webhook\1/…"),
    (re.compile(r"\bbot\d{5,}:[A-Za-z0-9_-]{20,}"), "bot…"),
    (re.compile(r"(?i)(authorization['\"]?\s*[:=]\s*['\"]?)[^'\"\n]+"), r"\1…"),
    (re.compile(r"\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+", re.I), r"\1 …"),
    (re.compile(r"(\s(?:-u|--user|--password)[\s=]+)\S+"), r"\1…"),
    (re.compile(r"(?i)\b(auth\s*=\s*)\([^)]*\)"), r"\1(…)"),
    (re.compile(r"(?i)(token|secret|password|passwd|pwd|api[_-]?key|chat[_-]?id|key)(\s*[:=]\s*)(['\"]?)[^\s'\"]+\3"), r"\1\2…"),
    (re.compile(r"[A-Za-z0-9+/_=-]{32,}"), "…"),
]
MAX_LEN = 120


def redact(line: str) -> str:
    out = line.strip()
    for pattern, repl in _RULES:
        out = pattern.sub(repl, out)
    return out if len(out) <= MAX_LEN else out[: MAX_LEN - 1] + "…"


def leaked(model_text: str, secrets: list[str]) -> list[int]:
    """Indexes of secrets (12+ chars) that appear verbatim in the serialized model."""
    return [i for i, s in enumerate(secrets) if len(s) >= 12 and s in model_text]
