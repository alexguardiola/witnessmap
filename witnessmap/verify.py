"""Check what people declared a job touches against the code the job runs.

For each job: find the files its commands run (scripts, imported modules, named config files), read their
live lines, and look for what they mention: n8n webhooks, URLs, docker containers, hint patterns. A declared
touch that the code mentions becomes `verified=code` with file:line evidence and a kind proof; anything else
stays `attested` or `declared`, and anything found but not declared is drift.
"""
from __future__ import annotations

import ast
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path

from .model import Graph, Job, is_within, parent_of
from .redact import redact
from .resolve import Resolver, urls_in

MAX_FILES = 60
MAX_BYTES = 2 * 1024 * 1024
MAX_EVIDENCE = 20
EXCLUDED_DIRS = {"tests", ".venv", "node_modules", ".git", "__pycache__"}
CONFIG_SUFFIXES = (".yaml", ".yml", ".json", ".toml", ".ini")
SHELLS = {"bash", "sh", "zsh", "dash"}
WRAPPERS = SHELLS | {"env", "nice", "ionice", "flock", "timeout", "sudo", "nohup", "time", "exec", "command"}
_PYTHON = re.compile(r"^python[\d.]*$")
_TOKEN = re.compile(r"[\w$~{}./+@-]+")
_MODULE = re.compile(r"(?<![\w-])-m\s+([A-Za-z_][\w.]*)")
_EXEC_CALL = re.compile(r"\b(?:subprocess\.\w+|Popen|check_output|check_call|os\.system|os\.exec\w+|os\.spawn\w+|execv\w*|run)\s*\(")
_OFF = re.compile(r"witnessmap:\s*off\b")
_ON = re.compile(r"witnessmap:\s*on\b")
_WEBHOOK = re.compile(r"/webhook(?:-test)?/([^\s'\"?#)\]}]+)")
_DOCKER_VERBS = r"restart|exec|cp|stop|start|kill"
_DOCKER = re.compile(rf"\bdocker(?:[ -]compose)?(?:\s+-\S+(?:\s+(?!(?:{_DOCKER_VERBS})\b)[^\s-]\S*)?)*\s+({_DOCKER_VERBS})\b(.*)")
_VALUE_FLAGS = {"-u", "--user", "-w", "--workdir", "-e", "--env", "-f", "--file", "-p", "--project-name"}
# Keys whose value is text for people. A URL there says what an entry is about, not what the job calls.
_PROSE = re.compile(r"""^\s*(?:-\s*)?["']?(?:description|title|summary|comment|comments|note|notes|help|doc|docs|about)["']?\s*[:=]""",
                    re.I)
_STOP = re.compile(r"&&|\|\||[;|<>()`]")


@dataclass
class Scan:
    files: list[Path] = field(default_factory=list)
    roots: list[Path] = field(default_factory=list)


def _resolve_dir(value: str, job: Job) -> Path | None:
    """A `cd` target becomes an extra root only inside the code root or a path_map target."""
    allowed = [Path(job.code_root).expanduser().resolve()] + [target for _, target in _path_map(job)]
    for ref in _refs(value, job, [], None):
        real = ref.resolve()
        if real.is_dir() and any(real == a or a in real.parents for a in allowed):
            return real
    return None


def _path_map(job: Job) -> list[tuple[str, Path]]:
    base = Path(job.code_root).expanduser()
    out = []
    for prefix, local in job.path_map.items():
        target = Path(local).expanduser()
        out.append((prefix.rstrip("/") or "/", (target if target.is_absolute() else base / target).resolve()))
    return sorted(out, key=lambda kv: -len(kv[0]))


def _refs(token: str, job: Job, extra: list[Path], here: Path | None) -> list[Path]:
    """Candidate local paths for one path token, best first. Only places the job's code lives are tried."""
    token = token.strip().rstrip(",")
    for home in ("${HOME}/", "$HOME/"):
        if token.startswith(home):
            token = "~/" + token[len(home):]
    if token.startswith("$"):
        token = re.sub(r"^\$(?:\{\w+\}|\w+|\([^)]*\))/?", "", token)
        if not token:
            return []
        token = "./" + token.lstrip("/")
    root = Path(job.code_root).expanduser().resolve()
    if token.startswith("/"):
        for prefix, local in _path_map(job):
            if token == prefix or token.startswith(prefix.rstrip("/") + "/"):
                return [(local / token[len(prefix):].lstrip("/")).resolve()]
        return []
    if token.startswith("~/"):
        return [(root / token[2:]).resolve()]
    bases = ([here] if here else []) + [root] + extra
    return [(b / token).resolve() for b in bases]


def _bases(job: Job, extra: list[Path]) -> list[Path]:
    root = Path(job.code_root).expanduser().resolve()
    seen, out = set(), []
    for b in [root, *extra, *(p for _, p in _path_map(job))]:
        if b not in seen:
            seen.add(b)
            out.append(b)
    return out


def _usable(path: Path, bases: list[Path]) -> Path | None:
    """The file when it is a readable text file inside the job's code, not a secret, test or dependency."""
    try:
        path = path.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    base = next((b for b in bases if path.is_relative_to(b)), None)
    if base is None or not path.is_file():
        return None
    rel = path.relative_to(base)
    name = path.name
    if set(rel.parts[:-1]) & EXCLUDED_DIRS or name == ".env" or name.startswith(".env.") or name.endswith(".bak"):
        return None
    try:
        if path.stat().st_size > MAX_BYTES:
            return None
        with path.open("rb") as fh:
            if b"\0" in fh.read(1024):
                return None
    except OSError:
        return None
    return path


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _strip_comment(line: str) -> str:
    quote = None
    for i, ch in enumerate(line):
        if quote:
            if ch == quote and line[i - 1] != "\\":
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1].isspace()):
            return line[:i]
    return line


def code_lines(text: str) -> list[tuple[int, str]]:
    """(line number, code) for the live lines: no comments, nothing between `witnessmap: off` and `on`."""
    out, off = [], False
    for number, raw in enumerate(text.splitlines(), 1):
        if _OFF.search(raw):
            off = True
            continue
        if _ON.search(raw):
            off = False
            continue
        stripped = raw.strip()
        if off or not stripped or stripped.startswith(("#", "//")):
            continue
        code = _strip_comment(raw).rstrip()
        if code.strip():
            out.append((number, code))
    return out


def _tokens(line: str) -> list[str]:
    try:
        lex = shlex.shlex(line, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        lex.commenters = ""
        return list(lex)
    except ValueError:
        return [t.strip("'\"") for t in re.findall(r"[^\s]+", line)]


def _kind_of(path: Path, text: str) -> str:
    first = text[:200].splitlines()[0] if text else ""
    if path.suffix == ".py" or (first.startswith("#!") and "python" in first):
        return "python"
    if path.suffix in (".sh", ".bash", ".zsh") or (first.startswith("#!") and re.search(r"\b(ba|z|da)?sh\b", first)):
        return "shell"
    return "other"


def _module_files(name: str, bases: list[Path]) -> list[Path]:
    parts = name.split(".")
    for base in bases:
        stem = base.joinpath(*parts)
        for cand in (Path(str(stem) + ".py"), stem / "__init__.py"):
            if cand.is_file():
                return [cand]
    return []


def _py_imports(text: str, here: Path, bases: list[Path]) -> list[Path]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []
    search = [here, *bases]
    out: list[Path] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                out += _module_files(alias.name, search)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = here
                for _ in range(node.level - 1):
                    base = base.parent
                roots = [base]
            else:
                roots = search
            module = node.module or ""
            if module:
                out += _module_files(module, roots)
            for alias in node.names:
                out += _module_files(f"{module}.{alias.name}" if module else alias.name, roots)
    return out


def _exec_lines(lines: list[tuple[int, str]]) -> list[str]:
    """Python lines that run something, including the continuation lines of a multi-line call."""
    out, i = [], 0
    while i < len(lines):
        code = lines[i][1]
        m = _EXEC_CALL.search(code)
        if not m:
            i += 1
            continue
        depth = code[m.start():].count("(") - code[m.start():].count(")")
        out.append(code)
        j = i + 1
        while depth > 0 and j < len(lines) and j - i <= 15:
            out.append(lines[j][1])
            depth += lines[j][1].count("(") - lines[j][1].count(")")
            j += 1
        i = max(j, i + 1)
    return out


def _string_literals(code: str) -> list[str]:
    return [a or b for a, b in re.findall(r"""'([^'\n]*)'|"([^"\n]*)\"""", code)]


def _followed_tokens(kind: str, text: str) -> tuple[list[str], list[str]]:
    """(path tokens, module names) a file's live lines point to."""
    lines = code_lines(text)
    if kind == "python":
        scope = _exec_lines(lines)
        chunks = [s for code in scope for s in _string_literals(code)]
        chunks += [s for _, code in lines for s in _string_literals(code) if any(x in s for x in CONFIG_SUFFIXES)]
        modules = [m for code in scope for m in _MODULE.findall(code)]
        for code in scope:
            lits = _string_literals(code)
            modules += [b for a, b in zip(lits, lits[1:]) if a == "-m" and re.fullmatch(r"[A-Za-z_][\w.]*", b)]
    else:
        chunks = [code for _, code in lines if code.split()[0] not in ("echo", "printf")]
        modules = [m for c in chunks for m in _MODULE.findall(c)]
    paths = []
    for chunk in chunks:
        for tok in _TOKEN.findall(chunk):
            if tok.endswith((".sh", ".py", ".bash") + CONFIG_SUFFIXES):
                paths.append(tok)
    return paths, modules


def _command_refs(job: Job, extra: list[Path]) -> tuple[list[str], list[str]]:
    """Path tokens and module names the raw commands run; `cd X` adds X to the roots."""
    paths: list[str] = []
    modules: list[str] = []

    def walk(line: str, depth: int = 0) -> None:
        toks = _tokens(line)
        i = 0
        while i < len(toks):
            tok = toks[i]
            base = tok.rsplit("/", 1)[-1]
            if tok in (">", ">>", ">&", "<", "<<", "<&", "&>") or re.fullmatch(r"\d*[<>]+&?\d*", tok):
                i += 2 if tok in (">", ">>", "<", "<<", "&>") else 1
                continue
            if tok == "cd" and i + 1 < len(toks):
                d = _resolve_dir(toks[i + 1], job)
                if d is not None and d not in extra:
                    extra.append(d)
                i += 2
                continue
            if tok == "-c" and i > 0 and toks[i - 1].rsplit("/", 1)[-1] in SHELLS and i + 1 < len(toks):
                if depth < 3:
                    walk(toks[i + 1], depth + 1)
                i += 2
                continue
            if tok == "-m" and i + 1 < len(toks):
                modules.append(toks[i + 1])
                i += 2
                continue
            if tok.startswith("-"):
                if "=" in tok and "/" in tok.split("=", 1)[1]:
                    paths.append(tok.split("=", 1)[1])
            elif base in WRAPPERS or _PYTHON.match(base) or re.fullmatch(r"[&|;()]+", tok):
                pass
            elif "/" in tok or "." in base:
                paths.append(tok)
            i += 1

    for line in job.commands:
        walk(_strip_comment(line))
    return paths, modules


def scan_job(job: Job) -> Scan:
    """The files a job's commands run, followed through scripts, imports and named config files."""
    extra: list[Path] = []
    paths, modules = _command_refs(job, extra)
    bases = _bases(job, extra)
    scan = Scan(roots=bases)
    seen: set[Path] = set()
    queue: list[tuple[Path | None, Path]] = []

    def add(candidates: list[Path], here: Path | None) -> None:
        for cand in candidates:
            ok = _usable(cand, bases)
            if ok is not None and str(ok) in job.source_files:
                return  # a collector reads this file; what it describes is not something this job calls
            if ok is not None:
                if ok not in seen and len(seen) < MAX_FILES:
                    seen.add(ok)
                    queue.append((here, ok))
                return

    for tok in paths:
        add(_refs(tok, job, extra, None), None)
    for mod in modules:
        add(_module_files(mod, bases), None)
    done = 0
    while done < len(queue) and len(scan.files) < MAX_FILES:
        _, path = queue[done]
        done += 1
        scan.files.append(path)
        text = _read(path)
        kind = _kind_of(path, text)
        if kind == "other":
            continue
        toks, mods = _followed_tokens(kind, text)
        for tok in toks:
            add(_refs(tok, job, extra, path.parent), path.parent)
        for mod in mods:
            add(_module_files(mod, [path.parent, *bases]), path.parent)
        if kind == "python":
            for cand in _py_imports(text, path.parent, bases):
                add([cand], path.parent)
    return scan


def job_files(job: Job) -> list[Path]:
    return scan_job(job).files


def _docker_names(verb: str, rest: str) -> list[str]:
    toks = _STOP.split(rest, 1)[0].split()
    args, i = [], 0
    while i < len(toks):
        if toks[i].startswith("-"):
            i += 2 if toks[i] in _VALUE_FLAGS else 1
            continue
        args.append(toks[i])
        i += 1
    if verb == "cp":
        for arg in args[:2]:
            m = re.match(r"^([\w.-]+):", arg)
            if m:
                return [m.group(1)]
        return []
    names = []
    for arg in args:
        if not re.fullmatch(r"[\w.-]+", arg):
            break
        names.append(arg)
    return names if verb in ("restart", "stop", "start", "kill") else names[:1]


def _keys_for(code: str, resolver: Resolver, hints: list[tuple[re.Pattern, str]],
              webhooks: dict[str, str]) -> list[str]:
    keys: list[str] = []
    for path in _WEBHOOK.findall(code):
        if path in webhooks:
            keys.append(webhooks[path])
    for url in urls_in(code):
        hook = _WEBHOOK.search(url)
        if hook and hook.group(1) in webhooks:
            continue
        element, hostport = resolver.url(url)
        if element:
            keys.append(element)
        elif hostport:
            keys.append(f"url:{hostport}")
    for m in _DOCKER.finditer(code):
        for name in _docker_names(m.group(1), m.group(2)):
            element = resolver.container(name)
            if element:
                keys.append(element)
    for pattern, target in hints:
        if pattern.search(code):
            keys.append(target)
    return list(dict.fromkeys(keys))


def code_evidence(files: list[Path], commands: list[str], roots: list[Path], resolver: Resolver,
                  hints: list[dict] | None = None, webhooks: dict[str, str] | None = None) -> dict[str, list[str]]:
    """{target key: evidence lines `path:line: code`}; a key is an element id or `url:<host:port>`."""
    compiled = []
    for h in hints or []:
        try:
            compiled.append((re.compile(str(h["match"])), str(h["to"])))
        except (re.error, KeyError):
            continue
    webhooks = webhooks or {}
    out: dict[str, list[str]] = {}

    def feed(label: str, lines: list[tuple[int, str]]) -> None:
        for number, code in lines:
            for key in _keys_for(code, resolver, compiled, webhooks):
                bucket = out.setdefault(key, [])
                line = f"{label}:{number}: {redact(code)}"
                if len(bucket) < MAX_EVIDENCE and line not in bucket:
                    bucket.append(line)

    for path in files:
        rel = next((str(path.relative_to(r)) for r in roots if path.is_relative_to(r)), path.name)
        lines = code_lines(_read(path))
        if path.suffix in CONFIG_SUFFIXES:
            lines = [(number, code) for number, code in lines if not _PROSE.match(code)]
        feed(rel, lines)
    feed("command", [(n, c) for n, c in enumerate((_strip_comment(c).strip() for c in commands), 1) if c])
    return out


_WRITES = [re.compile(p) for p in (
    r"""\bopen\([^)]*,\s*(?:mode\s*=\s*)?['"][rtbU]*[wax+][rwxabt+U]*['"]""",
    r"""\bopen\([^)]*mode\s*=\s*['"][rtbU]*[wax+]""",
    r"\.write_text\(|\.write_bytes\(|\bjson\.dump\(",
    r"\bINSERT\s+(?:INTO|OR)\b|\bUPDATE\s+[\w.\"`]+\s+SET\b|\bDELETE\s+FROM\b",
    r"\b(?:requests|httpx)\.(?:post|put|patch|delete)\(",
    r"(?:^|\s)(?:-X|--request)\s*(?:POST|PUT|PATCH|DELETE)\b",
    r"""\bcurl\b.*(?:^|\s)(?:-d|-F|--data[\w-]*|--form[\w-]*|--json)(?=[\s='"]|$)""",
    r"\bgit\s+(?:push|commit)\b|\brsync\b|\bscp\b",
    r"\bdocker(?:[ -]compose)?\s+(?:restart|stop|start|kill)\b",
)]
_READS = [re.compile(p) for p in (
    r"\.read_text\(|\.read_bytes\(|\bjson\.load\(",
    r"\bSELECT\b",
    r"\b(?:requests|httpx)\.get\(",
    r"\bwget\b|\bgit\s+(?:pull|fetch|clone)\b|\bpg_dump\b",
    r"\bdocker(?:[ -]compose)?\s+cp\s+[\w.-]+:",
)]
_NOTIFIES = [re.compile(p) for p in (
    r"sendMessage|send_message|\bnotify|\bapprise|\bntfy\b|healthchecks|\bhc-ping|\bhc\s+ping\b",
)]
_LLM = [re.compile(p) for p in (r"chat/completions|/api/chat\b|/api/generate\b|/embeddings\b|v1/messages\b",)]
_OPEN = re.compile(r"(?<![\w])open\(")
_CURL = re.compile(r"\bcurl\b")
ACCEPTS = {
    "reads": {"reads", "llm"},
    "writes": {"writes"},
    "notifies": {"notifies"},
    "llm": {"llm"},
    "syncs": {"reads", "writes"},
}


def _classes(line: str) -> set[str]:
    hit = set()
    if any(p.search(line) for p in _WRITES):
        hit.add("writes")
    reads = any(p.search(line) for p in _READS)
    if _OPEN.search(line) and not any(p.search(line) for p in _WRITES[:2]):
        reads = True
    if _CURL.search(line) and not any(p.search(line) for p in _WRITES[5:7]):
        reads = True
    if reads:
        hit.add("reads")
    if any(p.search(line) for p in _NOTIFIES):
        hit.add("notifies")
    if any(p.search(line) for p in _LLM):
        hit.add("llm")
    return hit


def _code_of(line: str) -> str:
    """The code part of an evidence line `path:line: code`."""
    parts = line.split(": ", 1)
    return parts[1] if len(parts) == 2 else line


def kind_proof(kind: str, lines: list[str], attest: str | None = None) -> str:
    """Does the code behave like the declared kind? matched, neutral, attested or contradicted."""
    hit: set[str] = set()
    for line in lines:
        hit |= _classes(_code_of(line))
    accepted = ACCEPTS.get(kind)
    if accepted is None:
        result = "matched" if hit else "neutral"
    elif hit & accepted:
        result = "matched"
    else:
        result = "contradicted" if hit else "neutral"
    if attest and result in ("contradicted", "neutral"):
        return "attested"
    return result


def _best_line(kind: str, lines: list[str]) -> str:
    for line in lines:
        if kind_proof(kind, [line]) == "matched":
            return line
    return lines[0]


def _ancestors(element_id: str) -> set[str]:
    out, parent = set(), parent_of(element_id)
    while parent:
        out.add(parent)
        parent = parent_of(parent)
    return out


def apply_job_evidence(g: Graph, job: Job, spec: dict, found: dict[str, list[str]], code_found: bool) -> None:
    """Turn evidence into relations (code, attested or declared) and drift for one job."""
    own = {job.id} | _ancestors(job.id)
    found = {k: v for k, v in found.items() if k not in own}
    skip = spec.get("verify_skip")
    touches = [t for t in spec.get("touches") or [] if isinstance(t, dict) and t.get("to") and t.get("kind")]
    ignores = [i for i in spec.get("touches_ignore") or [] if isinstance(i, dict) and i.get("to")]
    if not code_found and not skip:
        g.note("job_code_not_found", job.id, "no file the commands run was found under the job's code root")

    for touch in touches:
        to, kind = str(touch["to"]), str(touch["kind"])
        item = f"{job.id} -> {to}"
        lines = [line for key, ev in found.items() if is_within(key, to) for line in ev]
        attest = touch.get("attest")
        proof = None
        if skip:
            verified, evidence = "attested", f"attested: {skip}"
        elif lines:
            verified, evidence = "code", _best_line(kind, lines)
            proof = kind_proof(kind, lines, touch.get("kind_attest"))
            if proof == "contradicted":
                classes = sorted(set().union(*(_classes(_code_of(x)) for x in lines)))
                g.note("kind_contradicted", item, f"declared {kind}, the code shows {', '.join(classes)}")
            if attest:
                g.note("attest_now_proven", item, f"the code now shows it; drop the attest: {attest}")
        elif attest:
            verified, evidence = "attested", f"attested: {attest}"
        else:
            verified, evidence = "declared", ""
            g.note("touches_unverified", item, "declared, but nothing in the code the job runs mentions it")
        rel = g.rel(job.id, to, kind, str(touch.get("title") or kind), "registry",
                    technology=str(touch.get("technology") or ""), evidence=evidence, verified=verified, kind_proof=proof)
        if rel is not None and verified == "code" and rel["verified"] == "code" and rel["kind_proof"] is None:
            rel["kind_proof"] = proof

    for ign in ignores:
        if not ign.get("reason"):
            g.note("missing_reason", f"{job.id} -> {ign['to']}", "touches_ignore needs a reason")
        elif not skip and not any(is_within(k, str(ign["to"])) for k in found):
            g.note("touches_ignore_stale", f"{job.id} -> {ign['to']}", "the code no longer mentions it")
    if skip:
        return

    declared = [str(t["to"]) for t in touches]
    ignored = [str(i["to"]) for i in ignores]
    for key, ev in found.items():
        if any(is_within(key, i) for i in ignored):
            continue
        if any(is_within(key, d) or is_within(d, key) for d in declared):
            continue
        if key.startswith("url:"):
            g.note("unresolved_url", f"{job.id} -> {key[4:]}", ev[0])
        else:
            g.note("touches_candidate", f"{job.id} -> {key}", ev[0])


def verify_jobs(g: Graph, jobs: list[Job], cfg_jobs: dict, resolver: Resolver, hints: list[dict],
                webhooks: dict[str, str]) -> None:
    """Verify every job's declared touches against its code; results land in `g` as relations and drift."""
    cfg_jobs = cfg_jobs or {}
    for job in jobs:
        scan = scan_job(job)
        found = code_evidence(scan.files, job.commands, scan.roots, resolver, hints, webhooks)
        apply_job_evidence(g, job, cfg_jobs.get(job.id) or {}, found, bool(scan.files))
