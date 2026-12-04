"""Reverse proxies: Caddyfile, nginx config and Traefik labels become `routes` relations.

A route is `proxy -[routes]-> upstream`, titled with the public host, known from configuration. What cannot be
placed (an upstream no element owns, a variable, a socket, syntax the reader does not follow) becomes drift;
only a missing or unreadable file raises, so the caller marks the whole source failed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..config import Config
from ..model import Graph, ident
from ..resolve import Resolver
from .compose import ComposeHost, image_name

MAX_BYTES = 2_000_000
MAX_FILES = 100
MAX_STEPS = 2000
MAX_IMPORT_DEPTH = 8
TITLE_MAX = 60
PASS_DIRECTIVES = ("proxy_pass", "fastcgi_pass", "grpc_pass", "uwsgi_pass", "scgi_pass")
BLOCK = "unparsed_proxy_block"


@dataclass
class Node:
    words: list[str]
    line: int
    file: str
    children: list["Node"] | None = None


class Tree:
    """The directory a proxy config lives in: every file read or included must stay inside it."""

    def __init__(self, base: Path):
        self.base = base.resolve()
        self.reads = 0

    def label(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.base).as_posix()
        except ValueError:
            return path.name

    def inside(self, path: Path) -> bool:
        try:
            path.resolve().relative_to(self.base)
            return True
        except (ValueError, OSError):
            return False

    def read(self, path: Path) -> str:
        self.reads += 1
        with path.open("rb") as fh:
            return fh.read(MAX_BYTES).decode("utf-8", "replace")

    def glob(self, pattern: str, here: Path) -> tuple[list[Path], str]:
        """Files an include or import names, relative to the base or the including file; or why none."""
        parts = Path(pattern).parts
        if not pattern or pattern.startswith(("/", "~")) or ".." in parts or "\x00" in pattern:
            return [], "the path leaves the config directory"
        for folder in dict.fromkeys((self.base, here)):
            try:
                found = sorted(p for p in folder.glob(pattern) if p.is_file())
            except (OSError, ValueError, NotImplementedError):
                continue
            kept = [p for p in found if self.inside(p)]
            if kept:
                return kept, ""
            if found:
                return [], "the path leaves the config directory"
        return [], "" if re.search(r"[*?\[]", pattern) else "no such file"


def _where(node: Node) -> str:
    return f"{node.file}:{node.line}"


def _short(text: str) -> str:
    return text if len(text) <= TITLE_MAX else text[: TITLE_MAX - 1] + "…"


def _proxy_element(g: Graph, host: str, spec: dict, image: str, title: str) -> str:
    named = spec.get("proxy")
    if named:
        eid = f"{host}.{ident(named)}"
        if eid in g.elements:
            return eid
        g.note(BLOCK, f"{host}.proxy", f"proxy service {named!r} is not a service of host {host}")
    else:
        for eid, el in sorted(g.elements.items()):
            if el["parent"] == host and el["kind"] == "proxy" and image_name(el["technology"]) == image:
                return eid
    eid = f"{host}.proxy"
    g.add(eid, "proxy", title, f"{image}:{host}", technology=image)
    return eid


ENV = re.compile(r"\{\$([A-Za-z_]\w*)(?::([^}]*))?\}")


def _target(raw: str, dialect: str) -> tuple[str, str]:
    """("ok", host[:port]) | ("dynamic", why) | ("socket", "") | ("bad", "") for one upstream as written."""
    text = ENV.sub(lambda m: m.group(2) if m.group(2) is not None else m.group(0), raw.strip())
    scheme = ""
    m = re.match(r"^([a-z][a-z0-9+.\-]*)://(.*)$", text, re.I)
    if m:
        scheme, text = m.group(1).lower(), m.group(2)
    if "+" in scheme and dialect == "caddy":
        return "dynamic", f"{scheme} lookup"
    if re.match(r"^unix(\+h2c)?[/:]", text, re.I) or scheme == "unix":
        return "socket", ""
    text = text.rpartition("@")[2]
    host = re.match(r"^[^/?#]*", text).group(0)
    if dialect == "caddy" and "{" in host:
        return "dynamic", "placeholder"
    if dialect == "nginx" and "$" in host:
        static = re.match(r"^([\w.\-\[\]]+(?::\d+)?)\$", host)
        if static is None:
            return "dynamic", "variable"
        host = static.group(1)
    return ("ok", host.lower()) if host else ("bad", "")


def _route(g: Graph, resolver: Resolver, proxy: str, titles: list[str], prefix: str, hostport: str, loc: str,
           tech: str) -> int:
    target = resolver.host(hostport)
    if target is None:
        g.note("unresolved_upstream", f"{proxy} -> {hostport}", loc)
        return 0
    before = len(g.relations)
    for title in titles:
        g.rel(proxy, target, "routes", title, f"{prefix}:{title}", technology=tech, evidence=loc)
    return len(g.relations) - before


def _place(g: Graph, resolver: Resolver, proxy: str, titles: list[str], prefix: str, raw: str, node: Node,
           tech: str, dialect: str) -> int:
    kind, hostport = _target(raw, dialect)
    loc = _where(node)
    if kind == "ok":
        return _route(g, resolver, proxy, titles, prefix, hostport, loc, tech)
    if kind == "dynamic":
        g.note("dynamic_upstream", loc, f"{tech}: {hostport} in the upstream cannot be resolved from the file")
    elif kind == "socket":
        g.note("unresolved_upstream", f"{proxy} -> unix socket", f"{loc} (unix socket)")
    else:
        g.note(BLOCK, loc, f"{tech}: no upstream address")
    return 0


class Budget:
    def __init__(self) -> None:
        self.steps = 0

    def spend(self) -> bool:
        self.steps += 1
        return self.steps <= MAX_STEPS


CADDY_TOKEN = re.compile(r"""\s+|#.*|"(?:\\.|[^"\\])*"?|`[^`]*`?|[^\s"`]+""")


def _caddy_tokens(line: str) -> list[tuple[str, bool]]:
    out: list[tuple[str, bool]] = []
    for m in CADDY_TOKEN.finditer(line):
        t = m.group(0)
        if t[0].isspace() or t[0] == "#":
            continue
        if t[0] in "\"`":
            out.append((t[1:-1] if len(t) > 1 and t[-1] == t[0] else t[1:], True))
        else:
            out.append((t, False))
    return out


def _parse_caddy(text: str, label: str, g: Graph) -> list[Node]:
    roots: list[Node] = []
    stack: list[Node] = []
    pending: list[str] = []
    start = 0

    def flush() -> None:
        nonlocal pending
        if pending:
            (stack[-1].children if stack else roots).append(Node(pending, start, label))
            pending = []

    for lineno, raw in enumerate(text.splitlines(), 1):
        for tok, quoted in _caddy_tokens(raw):
            if tok == "{" and not quoted:
                node = Node(pending, start or lineno, label, [])
                (stack[-1].children if stack else roots).append(node)
                stack.append(node)
                pending = []
            elif tok == "}" and not quoted:
                flush()
                if stack:
                    stack.pop()
                else:
                    g.note(BLOCK, f"{label}:{lineno}", "closing brace without an opening one")
            else:
                if not pending:
                    start = lineno
                pending.append(tok)
        if pending and not pending[-1].endswith(","):
            flush()
    flush()
    for node in stack:
        g.note(BLOCK, f"{label}:{node.line}", "block is never closed")
    return roots


def _site_titles(node: Node, g: Graph) -> list[str]:
    titles: list[str] = []
    for word in node.words:
        for part in word.split(","):
            part = ENV.sub(lambda m: m.group(2) if m.group(2) is not None else m.group(0), part.strip())
            part = re.sub(r"^[a-z][a-z0-9+.\-]*://", "", part, flags=re.I).split("/", 1)[0]
            if "{" in part:
                g.note(BLOCK, _where(node), "site address uses a placeholder that has no default")
            if part and _short(part) not in titles:
                titles.append(_short(part))
    return titles


def _caddy_upstreams(node: Node, g: Graph) -> list[str]:
    args = node.words[1:]
    if args and args[0][:1] in ("/", "*", "@"):
        args = args[1:]
    for child in node.children or []:
        if child.words and child.words[0] == "to":
            args = args + child.words[1:]
        elif child.words and child.words[0] == "dynamic":
            g.note("dynamic_upstream", _where(child), "reverse_proxy: dynamic upstreams cannot be resolved from the file")
    return args


def collect_caddy(cfg: Config, g: Graph, resolver: Resolver, host: str, spec: dict) -> int:
    path = cfg.resolve_path(spec["caddyfile"])
    tree = Tree(path.parent)
    text = tree.read(path)
    roots = _parse_caddy(text, tree.label(path), g)
    if roots and all(n.children is None for n in roots) and roots[0].words[0] != "import":
        roots = [Node(roots[0].words, roots[0].line, roots[0].file, roots[1:])]
    snippets: dict[str, list[Node]] = {}

    def register(nodes: list[Node]) -> None:
        for n in nodes:
            if n.children is not None and len(n.words) == 1 and re.fullmatch(r"\(.+\)", n.words[0]):
                snippets.setdefault(n.words[0][1:-1], n.children)

    register(roots)
    proxy = _proxy_element(g, host, spec, "caddy", "Caddy")
    budget, count = Budget(), 0
    stack = [(iter(roots), None, 0, (("f", str(path.resolve())),))]
    while stack:
        it, titles, depth, chain = stack[-1]
        node = next(it, None)
        if node is None:
            stack.pop()
            continue
        if not node.words:
            continue
        name = node.words[0]
        if name == "import" and node.children is None:
            nodes = _caddy_import(g, tree, node, snippets, register, depth, chain, budget)
            if nodes is not None:
                stack.append((iter(nodes[0]), titles, depth + 1, nodes[1]))
        elif titles is None:
            if node.children is not None and not re.fullmatch(r"\(.+\)", name):
                stack.append((iter(node.children), _site_titles(node, g), depth, chain))
            elif node.children is None:
                g.note(BLOCK, _where(node), f"directive {name!r} outside any site block")
        elif name in ("reverse_proxy", "php_fastcgi"):
            upstreams = _caddy_upstreams(node, g)
            if not upstreams and not any(c.words and c.words[0] == "dynamic" for c in node.children or []):
                g.note(BLOCK, _where(node), f"{name} has no upstream")
            for raw in upstreams:
                count += _place(g, resolver, proxy, titles, "caddy", raw, node, name, "caddy")
        elif node.children:
            stack.append((iter(node.children), titles, depth, chain))
    return count


def _caddy_import(g, tree, node, snippets, register, depth, chain, budget):
    here = _where(node)
    arg = node.words[1] if len(node.words) > 1 else ""
    if not arg:
        g.note(BLOCK, here, "import without an argument")
        return None
    if depth >= MAX_IMPORT_DEPTH or not budget.spend():
        g.note(BLOCK, here, "imports nest too deep or too often to follow")
        return None
    if arg in snippets:
        key = ("s", arg)
        if key in chain:
            g.note(BLOCK, here, "import loop")
            return None
        return snippets[arg], chain + (key,)
    files, why = tree.glob(arg, (tree.base / node.file).parent)
    if why:
        g.note(BLOCK, here, f"import not followed: {why}")
        return None
    merged: list[Node] = []
    for f in files:
        key = ("f", str(f.resolve()))
        if key in chain:
            g.note(BLOCK, here, "import loop")
            continue
        if tree.reads >= MAX_FILES:
            g.note(BLOCK, here, "too many imported files")
            break
        parsed = _parse_caddy(tree.read(f), tree.label(f), g)
        register(parsed)
        merged.extend(parsed)
    return (merged, chain + tuple(("f", str(f.resolve())) for f in files)) if merged else None


NGINX_TOKEN = re.compile(r"""\s+|#[^\n]*|[;{}]|"(?:\\.|[^"\\\n])*"?|'(?:\\.|[^'\\\n])*'?|(?:\$\{[^}\n]*\}?|[^\s;{}#"'])+""")


def _parse_nginx(text: str, label: str, g: Graph) -> list[Node]:
    roots: list[Node] = []
    stack: list[Node] = []
    words: list[str] = []
    start, line = 0, 1

    def flush() -> None:
        nonlocal words
        if words:
            (stack[-1].children if stack else roots).append(Node(words, start, label))
            words = []

    for m in NGINX_TOKEN.finditer(text):
        t = m.group(0)
        c = t[0]
        if c.isspace():
            line += t.count("\n")
        elif c == "#":
            continue
        elif c == ";":
            flush()
        elif c == "{":
            node = Node(words, start or line, label, [])
            (stack[-1].children if stack else roots).append(node)
            stack.append(node)
            words = []
        elif c == "}":
            flush()
            if stack:
                stack.pop()
            else:
                g.note(BLOCK, f"{label}:{line}", "closing brace without an opening one")
        else:
            if not words:
                start = line
            words.append(t[1:-1] if c in "\"'" and len(t) > 1 and t[-1] == c else t[1:] if c in "\"'" else t)
    flush()
    for node in stack:
        g.note(BLOCK, f"{label}:{node.line}", "block is never closed")
    return roots


def _nginx_roots(tree: Tree, path: Path, g: Graph) -> list[tuple[list[Node], tuple]]:
    if path.is_dir():
        files = [p for p in sorted(path.glob("*.conf")) if p.is_file() and tree.inside(p)]
        if not files:
            g.note(BLOCK, tree.label(path), "no *.conf files in the directory")
    else:
        tree.read(path)
        files = [path]
    return [(_parse_nginx(tree.read(f), tree.label(f), g), (("f", str(f.resolve())),)) for f in files]


def collect_nginx(cfg: Config, g: Graph, resolver: Resolver, host: str, spec: dict) -> int:
    path = cfg.resolve_path(spec["nginx"])
    tree = Tree(path if path.is_dir() else path.parent)
    roots = _nginx_roots(tree, path, g)
    upstreams: dict[str, list[tuple[str, Node]]] = {}
    records: list[tuple[list[str], Node]] = []
    budget = Budget()
    for nodes, chain in roots:
        stack = [(iter(nodes), None, 0, chain)]
        while stack:
            it, names, depth, chain = stack[-1]
            node = next(it, None)
            if node is None:
                stack.pop()
                continue
            name = node.words[0] if node.words else ""
            if name == "include" and node.children is None and len(node.words) == 2:
                inc = _nginx_include(g, tree, node, depth, chain, budget)
                if inc is not None:
                    stack.append((iter(inc[0]), names, depth + 1, inc[1]))
            elif name == "upstream" and node.children is not None and len(node.words) == 2:
                members = [(c.words[1], c) for c in node.children if c.words[:1] == ["server"] and len(c.words) > 1]
                upstreams.setdefault(node.words[1].lower(), members)
            elif name == "server" and node.children is not None:
                found = [w for c in node.children if c.words[:1] == ["server_name"] for w in c.words[1:] if w]
                stack.append((iter(node.children), tuple(dict.fromkeys(_short(w) for w in found)) or ("_",), depth, chain))
            elif name in PASS_DIRECTIVES and node.children is None and len(node.words) >= 2:
                records.append((list(names or ("_",)), node))
            elif node.children:
                stack.append((iter(node.children), names, depth, chain))
    proxy = _proxy_element(g, host, spec, "nginx", "nginx")
    count = 0
    for titles, node in records:
        count += _nginx_route(g, resolver, proxy, titles, node, upstreams)
    return count


def _nginx_route(g, resolver, proxy, titles, node, upstreams) -> int:
    directive, raw = node.words[0], node.words[1]
    kind, hostport = _target(raw, "nginx")
    if kind == "ok" and ":" not in hostport and hostport in upstreams:
        members = upstreams[hostport]
        if not members:
            g.note("unresolved_upstream", f"{proxy} -> {hostport}", f"{_where(node)} (upstream group has no servers)")
        return sum(_place(g, resolver, proxy, titles, "nginx", addr, node, directive, "nginx") for addr, _ in members)
    return _place(g, resolver, proxy, titles, "nginx", raw, node, directive, "nginx")


def _nginx_include(g, tree, node, depth, chain, budget):
    here = _where(node)
    if depth >= MAX_IMPORT_DEPTH or not budget.spend():
        g.note(BLOCK, here, "includes nest too deep or too often to follow")
        return None
    files, why = tree.glob(node.words[1], (tree.base / node.file).parent)
    if why:
        g.note(BLOCK, here, f"include not followed: {why}")
        return None
    merged: list[Node] = []
    for f in files:
        if ("f", str(f.resolve())) in chain:
            g.note(BLOCK, here, "include loop")
        elif tree.reads >= MAX_FILES:
            g.note(BLOCK, here, "too many included files")
            break
        else:
            merged.extend(_parse_nginx(tree.read(f), tree.label(f), g))
    return (merged, chain + tuple(("f", str(f.resolve())) for f in files)) if merged else None


def traefik_labels(svc: dict) -> dict[str, str]:
    raw = svc.get("labels")
    if isinstance(raw, dict):
        items = [(str(k), v) for k, v in raw.items()]
    elif isinstance(raw, list):
        items = [tuple(x.split("=", 1)) for x in raw if isinstance(x, str) and "=" in x]
    else:
        items = []
    return {k.strip().lower(): ("" if v is None else str(v).strip()) for k, v in items if k.strip().lower().startswith("traefik.")}


def _hosts(rule: str) -> list[str]:
    found = [h for m in re.finditer(r"\bHost\(([^)]*)\)", rule, re.I) for h in re.findall(r"[`\"]([^`\"]*)[`\"]", m.group(1))]
    found += [f"HostRegexp({m.group(1)})" for m in re.finditer(r"\bHostRegexp\(\s*(`[^`]*`|\"[^\"]*\")", rule, re.I)]
    return list(dict.fromkeys(_short(h) for h in found if h)) or [_short(rule)]


def collect_traefik(g: Graph, resolver: Resolver, ch: ComposeHost) -> int:
    fname = Path(ch.file).name
    labelled = {n: traefik_labels(s) for n, s in ch.services.items() if isinstance(s, dict) and n in ch.ids}
    labelled = {n: lab for n, lab in labelled.items() if lab and lab.get("traefik.enable", "").lower() != "false"}
    proxies = [ch.ids[n] for n, s in ch.services.items()
               if isinstance(s, dict) and n in ch.ids and image_name(str(s.get("image") or "")) == "traefik"]
    if not proxies:
        for name, lab in labelled.items():
            g.note(BLOCK, ch.ids[name], f"traefik labels but no traefik service in {fname}")
        return 0
    proxy = proxies[0]
    owners = {m.group(1): ch.ids[n] for n, lab in labelled.items() for k in lab
              if (m := re.fullmatch(r"traefik\.http\.services\.(.+)\.loadbalancer\.server\.port", k))}
    count = 0
    for name, lab in labelled.items():
        loc = f"{fname}: services.{name}.labels"
        routers: dict[str, dict[str, str]] = {}
        for key, value in lab.items():
            if m := re.fullmatch(r"traefik\.http\.routers\.(.+)\.(rule|service)", key):
                routers.setdefault(m.group(1), {})[m.group(2)] = value
        for router, fields in routers.items():
            if not fields.get("rule"):
                g.note(BLOCK, ch.ids[name], f"router {router} has no rule")
                continue
            target = ch.ids[name]
            if fields.get("service"):
                base, _, provider = fields["service"].partition("@")
                if provider == "internal":
                    continue
                if provider in ("", "docker") and base in owners:
                    target = owners[base]
                else:
                    g.note("unresolved_upstream", f"{proxy} -> {fields['service']}", loc)
                    continue
            before = len(g.relations)
            for title in _hosts(fields["rule"]):
                g.rel(proxy, target, "routes", title, f"traefik:{title}", technology="traefik", evidence=loc)
            count += len(g.relations) - before
    return count
