"""The front page of a generated map: one self-contained HTML file that says what the map knows and what it does not.

render(model, project, map_href) returns the whole page. Nothing is fetched (inline CSS, inline SVG, one small inline
script for the relative time and the drift filter) and the page reads fully with scripts off. Every string from the
model is escaped; the script never receives model data and never builds markup. The output depends only on the
arguments, so the same model gives the same bytes.

Models of schema v1 (no coverage, no blind spots) and models with no runtime evidence or health are drawn with an
explicit "not available" or "not measured" note instead of a zero that would look like good news.
"""
from __future__ import annotations

from datetime import datetime, timezone
from html import escape

from . import __version__

TRUST = ("config", "code", "observed", "attested", "declared")
FACTS = ("config", "code", "observed")
MEANING = {
    "config": "read from configuration",
    "code": "found in the code the job runs",
    "observed": "seen in runtime traffic",
    "attested": "stated by a person, with a reason",
    "declared": "stated by a person, nothing confirms it",
}
LIST_CAP = 12
DRIFT_CAP = 300
BLIND_CAP = 200
NA = "not available in this model"

OWL = [
    "...KK.......", "...KbK......", "...KBbK.....", "...KBBBKKKKK", "..KBBBBBBBBB", "..KBBbbbbbbb", "..KBbWWWWbbb",
    "..KBWWYYWWbb", "..KBWYPPYWbb", "..KBWYP+YWbb", "..KBWWYYWWbO", "..KBbWWWWbbO", "..KBBbbbbbbK", "..KBBBcccccc",
    ".KBBBcdccdcc", ".KBBccccdccc", ".KBBcdccccdc", ".KBBBccdcccc", ".KBBBcccccdc", "..KBBBcdcccc", "..KKBBBccccc",
    "....KBBBBccc", "....KKFKFKKK", "tTTTTTFTFTTT", "tttttttttttt",
]
OWL_COLORS = {"K": "#1b1a2e", "B": "#5c4232", "b": "#805e46", "c": "#ecd9b4", "d": "#c4a880", "W": "#f7f4ea",
              "Y": "#f5a623", "P": "#1b1a2e", "G": "#ffffff", "O": "#ff7020", "F": "#e6621a", "T": "#46342a",
              "t": "#68503a"}


def _owl() -> str:
    rects = []
    for y, half in enumerate(OWL):
        row = half.replace("+", "G") + half.replace("+", "P")[::-1]
        x = 0
        while x < len(row):
            ch, run = row[x], 1
            while x + run < len(row) and row[x + run] == ch:
                run += 1
            if ch != ".":
                rects.append(f'<rect x="{x}" y="{y}" width="{run}" height="1" fill="{OWL_COLORS[ch]}"/>')
            x += run
    return ('<svg class="owl" viewBox="0 0 24 25" role="img" aria-label="Witnessmap owl" shape-rendering="crispEdges">'
            "<title>Witnessmap owl</title>" + "".join(rects) + "</svg>")


CSS = """
:root{--bg:#f6f3ec;--surface:#fff;--ink:#1c1a16;--muted:#5d584d;--line:#ddd7c9;--accent:#b8460a;--on-accent:#fff;
--warn-bg:#fff1e3;--bad:#a8231a;--ok:#1d6b4a;--config:#1f5f8b;--code:#1d6f63;--observed:#5a4fb0;--attested:#a35f00;
--declared:#6d675a;--track:#ece7da}
@media (prefers-color-scheme:dark){:root{--bg:#141319;--surface:#1c1b23;--ink:#ece8df;--muted:#aaa59a;--line:#34323d;
--accent:#ff7a2b;--on-accent:#141319;--warn-bg:#2a1d14;--bad:#ff8a7a;--ok:#6fd0a0;--config:#6aaee0;--code:#5fcdb9;
--observed:#a79cf0;--attested:#f0a53a;--declared:#a8a294;--track:#2a2832}}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,
"Helvetica Neue",Arial,sans-serif}
.wrap{max-width:62rem;margin:0 auto;padding:0 16px}
header{padding:32px 0 8px}
main{padding-bottom:24px}
footer{border-top:1px solid var(--line);margin-top:40px;padding:20px 0 40px;color:var(--muted);font-size:.875rem}
.brand{display:flex;align-items:center;gap:10px;color:var(--muted);font-size:.875rem;letter-spacing:.04em;
text-transform:uppercase}
.owl{width:34px;height:36px;padding:3px;border-radius:8px;background:#f3e7d0;flex:none}
h1{font-size:clamp(1.75rem,5vw,2.75rem);line-height:1.1;margin:16px 0 6px;letter-spacing:-.02em;
overflow-wrap:anywhere}
h2{font-size:1.25rem;line-height:1.25;margin:0 0 4px}
h3{font-size:1rem;margin:20px 0 6px;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
section{margin-top:44px}
.lede{color:var(--muted);margin:0 0 16px;max-width:42rem}
.meta{color:var(--muted);margin:0}
.verdict{font-size:clamp(1.05rem,2.4vw,1.35rem);line-height:1.4;margin:18px 0 0;max-width:46rem}
.btn{display:inline-block;margin-top:18px;padding:10px 18px;border-radius:8px;background:var(--accent);
color:var(--on-accent);font-weight:600;text-decoration:none}
.btn:hover{filter:brightness(1.08)}
a:focus-visible,button:focus-visible,summary:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
.figs{display:grid;grid-template-columns:repeat(auto-fit,minmax(15rem,1fr));gap:14px;margin-top:28px}
.fig{background:var(--surface);border:1px solid var(--line);border-radius:12px;padding:18px 20px}
.fig .n{font-size:2.5rem;line-height:1.05;font-weight:700;letter-spacing:-.02em;font-variant-numeric:tabular-nums}
.fig .n.small{font-size:1.4rem;line-height:1.5;color:var(--muted)}
.fig .l{margin:4px 0 0;font-weight:600}
.fig .s{margin:2px 0 0;color:var(--muted);font-size:.875rem}
.fig.alert .n{color:var(--accent)}
.bar{display:flex;gap:2px;height:30px;border-radius:6px;overflow:hidden;background:var(--track);margin:14px 0 12px}
.seg{min-width:3px;background:var(--c)}
.hatch{background:repeating-linear-gradient(135deg,var(--c) 0 3px,transparent 3px 7px);box-shadow:inset 0 0 0 1px var(--c)}
.t-config{--c:var(--config)}.t-code{--c:var(--code)}.t-observed{--c:var(--observed)}
.t-attested{--c:var(--attested)}.t-declared{--c:var(--declared)}
.t-explained{--c:var(--ok)}.t-unexplained{--c:var(--accent)}.t-unresolved{--c:var(--declared)}
.legend{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(14rem,1fr));
gap:8px 20px}
.legend li{display:grid;grid-template-columns:18px 1fr;gap:2px 10px;align-items:start}
.sw{width:18px;height:18px;border-radius:4px;margin-top:3px;background:var(--c)}
.legend b{font-variant-numeric:tabular-nums}
.legend small{grid-column:2;color:var(--muted);font-size:.8125rem;margin-top:-2px}
.note{background:var(--surface);border:1px dashed var(--line);border-radius:10px;padding:12px 16px;color:var(--muted);
margin:12px 0 0}
.blind{background:var(--warn-bg);border:1px solid var(--accent);border-left-width:6px;border-radius:12px;
padding:20px 22px;margin-top:44px}
.blind h2{color:var(--accent)}
.blind .none{font-weight:700;font-size:1.1rem;margin:12px 0 0}
dl.items{margin:0}
dl.items div{padding:8px 0;border-top:1px solid var(--line)}
dl.items dt{font-weight:600;overflow-wrap:anywhere}
dl.items dd{margin:0;color:var(--muted);overflow-wrap:anywhere}
table{width:100%;border-collapse:collapse;margin-top:10px;font-size:.9375rem}
th,td{text-align:left;vertical-align:top;padding:9px 10px;border-top:1px solid var(--line);overflow-wrap:anywhere}
th{font-size:.8125rem;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);font-weight:600}
td.code,.code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.875em}
tr.failed td{background:var(--warn-bg)}
tr.failed td:first-child{box-shadow:inset 4px 0 0 var(--bad)}
.bad{color:var(--bad);font-weight:700}.good{color:var(--ok);font-weight:600}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin:10px 0 0}
.chips button{font:inherit;font-size:.875rem;padding:5px 12px;border-radius:999px;border:1px solid var(--line);
background:var(--surface);color:var(--ink);cursor:pointer}
.chips button[aria-pressed=true]{background:var(--ink);color:var(--bg);border-color:var(--ink)}
[hidden]{display:none!important}
.stats{display:flex;flex-wrap:wrap;gap:8px 24px;margin:12px 0 0;padding:0;list-style:none}
.stats b{font-variant-numeric:tabular-nums}
.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(19rem,1fr));gap:8px 28px}
.more{color:var(--muted);margin:8px 0 0;font-size:.875rem}
details{margin-top:18px}
summary{cursor:pointer;font-weight:600}
.nowrap{white-space:nowrap}
@media (max-width:480px){.nowrap{white-space:normal}.blind{padding:16px}table.stack thead{position:absolute;left:-9999px}
table.stack tr{display:block;padding:10px 0;border-top:1px solid var(--line)}
table.stack td{display:block;border:0;padding:1px 4px}table.stack td:first-child{font-weight:700}}
@media print{:root{--bg:#fff;--surface:#fff;--ink:#000;--muted:#333;--line:#bbb}.btn,.chips{display:none!important}
section,.fig,.blind{break-inside:avoid}body{font-size:11pt}}
"""

JS = """
(function(){
var t=document.querySelector("time[data-rel]"),o=document.getElementById("rel");
if(t&&o){var d=Date.parse(t.getAttribute("datetime"));if(!isNaN(d)){var s=Math.round((Date.now()-d)/1000),
u=[["day",86400],["hour",3600],["minute",60]],r="just now";if(s<0){r=""}else{for(var i=0;i<u.length;i++){
if(s>=u[i][1]){var n=Math.floor(s/u[i][1]);r=n+" "+u[i][0]+(n>1?"s":"")+" ago";break}}}
if(r)o.textContent="("+r+")"}}
var box=document.getElementById("kinds"),rows=document.querySelectorAll("tr[data-kind]");
if(box&&rows.length){var bs=box.querySelectorAll("button");box.hidden=false;
for(var j=0;j<bs.length;j++){bs[j].addEventListener("click",function(e){var k=e.currentTarget.getAttribute("data-k");
for(var a=0;a<bs.length;a++)bs[a].setAttribute("aria-pressed",bs[a]===e.currentTarget?"true":"false");
for(var b=0;b<rows.length;b++)rows[b].hidden=k!==""&&rows[b].getAttribute("data-kind")!==k})}}
})();
"""


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def _pct(value: object) -> str:
    if not isinstance(value, (int, float)):
        return "n/a"
    return f"{value:.0f}%" if float(value).is_integer() else f"{value:.1f}%"


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _when(text: str) -> str:
    try:
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return _e(text)
    if stamp.tzinfo:
        stamp = stamp.astimezone(timezone.utc)
    return _e(f"{stamp.day} {stamp:%b %Y, %H:%M}" + (" UTC" if stamp.tzinfo else ""))


def _more(total: int, shown: int) -> str:
    return f'<p class="more">and {total - shown} more</p>' if total > shown else ""


def _trust_counts(relations: list[dict]) -> dict[str, int]:
    counts = dict.fromkeys(TRUST, 0)
    for r in relations:
        if r.get("verified") in counts:
            counts[r["verified"]] += 1
    return counts


def _bar(parts: list[tuple[str, int, str]], label: str) -> str:
    segs = "".join(f'<span class="seg t-{key} {extra}" style="flex:{n}"></span>' for key, n, extra in parts if n > 0)
    return f'<div class="bar" role="img" aria-label="{_e(label)}">{segs}</div>'


def _legend(items: list[tuple[str, str, int, str, str]]) -> str:
    rows = "".join(f'<li><span class="sw t-{key} {extra}"></span><span>{_e(name)} <b>{n}</b></span>'
                   f"<small>{_e(text)}</small></li>" for key, name, n, text, extra in items)
    return f'<ul class="legend">{rows}</ul>'


def _header(model: dict, project: str, map_href: str | None, facts: int, total: int, drift: int, blind) -> str:
    generated = model.get("generated") or ""
    parts = [f"{facts} of {total} relations are facts.", f"{drift} open drift."]
    parts.append(f"{_plural(blind, 'blind spot')}." if blind is not None else "Blind spots are not available in this model.")
    link = f'<a class="btn" href="{_e(map_href)}">Open the map</a>' if map_href else ""
    when = (f'<p class="meta">Generated <time datetime="{_e(generated)}" data-rel>{_when(generated)}</time> '
            '<span id="rel"></span></p>') if generated else ""
    return (f'<header><div class="wrap"><div class="brand">{_owl()}<span>Witnessmap report</span></div>'
            f"<h1>{_e(project)}</h1>{when}<p class=\"verdict\">{_e(' '.join(parts))}</p>{link}</div></header>")


def _figures(cov: dict | None, facts: int, total: int, drift: int, accepted: int) -> str:
    rel = (cov or {}).get("relations") or {}
    share = _pct(rel.get("fact_pct")) if rel.get("fact_pct") is not None else _pct(100 * facts / total if total else None)
    fig1 = (f'<div class="fig"><div class="n">{share}</div><p class="l">of relations are facts</p>'
            f'<p class="s">{facts} of {total} come from config, code or runtime traffic</p></div>')
    if cov is None:
        fig2 = (f'<div class="fig"><div class="n small">{NA}</div><p class="l">of observed traffic is explained</p></div>')
    elif not cov.get("runtime"):
        fig2 = ('<div class="fig"><div class="n small">n/a</div><p class="l">of observed traffic is explained</p>'
                '<p class="s">not measured: no runtime evidence configured</p></div>')
    else:
        run = cov["runtime"]
        fig2 = (f'<div class="fig"><div class="n">{_pct(run.get("explained_pct"))}</div>'
                '<p class="l">of observed traffic is explained</p>'
                f'<p class="s">{int(run.get("explained") or 0)} of {int(run.get("explained") or 0) + int(run.get("unexplained") or 0)} '
                f'observed edges between known elements match the map</p></div>')
    klass = " alert" if drift else ""
    sub = f"{accepted} accepted, not counted" if accepted else "none accepted"
    fig3 = (f'<div class="fig{klass}"><div class="n">{drift}</div><p class="l">open drift</p><p class="s">{sub}</p></div>')
    return f'<div class="figs">{fig1}{fig2}{fig3}</div>'


def _trust_section(relations: list[dict]) -> str:
    counts = _trust_counts(relations)
    parts = [(k, counts[k], "" if k in FACTS else "hatch") for k in TRUST]
    label = "Relations by how they are known: " + ", ".join(f"{k} {counts[k]}" for k in TRUST)
    legend = _legend([(k, k, counts[k], MEANING[k], "" if k in FACTS else "hatch") for k in TRUST])
    body = _bar(parts, label) if relations else '<p class="note">No relations in this model.</p>'
    return ('<section><h2>How each relation is known</h2><p class="lede">Solid is a fact. Hatched is a claim '
            f"nobody has checked.</p>{body}{legend}</section>")


def _runtime_section(cov: dict | None, model: dict, names: dict[str, str]) -> str:
    head = "<section><h2>Runtime evidence</h2>"
    if cov is None:
        return head + f'<p class="note">Runtime coverage is {NA}.</p></section>'
    run = cov.get("runtime")
    if not run:
        return head + '<p class="note">Not measured: no runtime evidence configured.</p></section>'
    ex, un, ur = (int(run.get(k) or 0) for k in ("explained", "unexplained", "unresolved"))
    bar = _bar([("explained", ex, ""), ("unexplained", un, ""), ("unresolved", ur, "hatch")],
               f"Observed edges: {ex} explained, {un} unexplained, {ur} unresolved")
    legend = _legend([
        ("explained", "Explained", ex, "traffic that matches a relation on the map", ""),
        ("unexplained", "Unexplained", un, "traffic no relation on the map accounts for", ""),
        ("unresolved", "Unresolved", ur, "traffic whose endpoints could not be placed on the map", "hatch")])
    sources = ", ".join(_e(s) for s in run.get("sources") or []) or "none named"
    stats = (f'<ul class="stats"><li><b>{int(run.get("silent") or 0)}</b> of <b>{int(run.get("checkable") or 0)}</b> '
             "checkable relations were silent in the window</li>"
             f"<li>Evidence from {sources}</li></ul>")
    drift = [d for d in model.get("drift") or [] if not d.get("accepted")]
    unexplained = [d for d in drift if d.get("kind") in ("observed_unmodeled", "observed_unresolved")]
    silent = [d for d in drift if d.get("kind") == "relation_silent"]
    seen = sorted((r for r in model.get("relations") or []
                   if r.get("verified") == "observed" and not str(r.get("source", "")).startswith("runtime:")),
                  key=lambda r: (-int((r.get("runtime") or {}).get("count") or 0), str(r.get("from")), str(r.get("to"))))

    def items(rows: list[dict], line) -> str:
        if not rows:
            return '<p class="more">None.</p>'
        lis = "".join(f"<div>{line(r)}</div>" for r in rows[:LIST_CAP])
        return f'<dl class="items">{lis}</dl>' + _more(len(rows), LIST_CAP)

    def drift_line(d: dict) -> str:
        return f'<dt class="code">{_e(d.get("item", ""))}</dt><dd>{_e(d.get("detail", ""))}</dd>'

    def seen_line(r: dict) -> str:
        rt = r.get("runtime") or {}
        a, b = names.get(r.get("from"), r.get("from")), names.get(r.get("to"), r.get("to"))
        last = f", last seen {_e(rt['last_seen'])}" if rt.get("last_seen") else ""
        return f'<dt>{_e(a)} to {_e(b)}</dt><dd>{int(rt.get("count") or 0)} calls via {_e(rt.get("source", "?"))}{last}</dd>'

    cols = (f"<div><h3>Unexplained traffic</h3>{items(unexplained, drift_line)}</div>"
            f"<div><h3>Silent arrows</h3>{items(silent, drift_line)}</div>"
            f"<div><h3>Claims the traffic confirmed</h3>{items(seen, seen_line)}</div>")
    return head + f'<p class="lede">What actually happened, set against what the map claims.</p>{bar}{legend}{stats}<div class="cols">{cols}</div></section>'


def _blind_section(blind: list[dict] | None) -> str:
    head = '<section class="blind" id="blind-spots"><h2>Blind spots: what this map cannot see</h2>'
    if blind is None:
        return head + f'<p class="none">Blind spots are {NA}.</p></section>'
    if not blind:
        return (head + '<p class="none">No blind spots reported</p><p class="lede">That means none were reported. '
                "It does not mean the map sees everything.</p></section>")
    groups: dict[str, list[dict]] = {}
    for b in sorted(blind, key=lambda b: (str(b.get("kind")), str(b.get("item")))):
        groups.setdefault(str(b.get("kind", "")), []).append(b)
    shown, out = 0, []
    for kind, rows in groups.items():
        if shown >= BLIND_CAP:
            break
        rows = rows[:BLIND_CAP - shown]
        shown += len(rows)
        lis = "".join(f'<div><dt>{_e(b.get("item", ""))}</dt><dd>{_e(b.get("detail", "")) or "No detail given."}</dd></div>'
                      for b in rows)
        out.append(f'<h3>{_e(kind)} ({len(groups[kind])})</h3><dl class="items">{lis}</dl>')
    lede = (f'<p class="lede">{_plural(len(blind), "thing")} the map does not cover. '
            "Treat anything here as unknown, not as absent.</p>")
    return head + lede + "".join(out) + _more(len(blind), shown) + "</section>"


def _drift_table(rows: list[dict], filterable: bool) -> str:
    body = "".join(f'<tr data-kind="{_e(d.get("kind", ""))}"><td class="code nowrap">{_e(d.get("kind", ""))}</td>'
                   f'<td class="code">{_e(d.get("item", ""))}</td><td>{_e(d.get("detail", ""))}</td></tr>'
                   for d in rows[:DRIFT_CAP])
    return ('<table class="stack"><thead><tr><th scope="col">Kind</th><th scope="col">Item</th><th scope="col">Detail</th></tr></thead>'
            f"<tbody>{body}</tbody></table>" + _more(len(rows), DRIFT_CAP))


def _drift_section(model: dict) -> str:
    entries = model.get("drift") or []
    open_ = [d for d in entries if not d.get("accepted")]
    accepted = [d for d in entries if d.get("accepted")]
    head = "<section><h2>Open drift</h2>"
    if not open_:
        body = '<p class="note">No open drift.</p>'
    else:
        kinds: dict[str, int] = {}
        for d in open_:
            kinds[str(d.get("kind", ""))] = kinds.get(str(d.get("kind", "")), 0) + 1
        chips = '<button type="button" data-k="" aria-pressed="true">All ' + str(len(open_)) + "</button>" + "".join(
            f'<button type="button" data-k="{_e(k)}" aria-pressed="false">{_e(k)} {n}</button>'
            for k, n in sorted(kinds.items()))
        body = (f'<p class="lede">Places where the documentation, the code or the traffic disagree.</p>'
                f'<div class="chips" id="kinds" hidden>{chips}</div>{_drift_table(open_, True)}')
    acc = ""
    if accepted:
        lis = "".join(f'<tr><td class="code">{_e(d.get("kind", ""))}</td><td class="code">{_e(d.get("item", ""))}</td>'
                      f'<td>{_e(d.get("accepted"))}</td></tr>' for d in accepted[:DRIFT_CAP])
        acc = (f"<details><summary>{len(accepted)} accepted</summary><table><thead><tr><th scope=\"col\">Kind</th>"
               f'<th scope="col">Item</th><th scope="col">Reason</th></tr></thead><tbody>{lis}</tbody></table>'
               f"{_more(len(accepted), DRIFT_CAP)}</details>")
    return head + body + acc + "</section>"


def _health_section(cov: dict | None, model: dict) -> str:
    head = "<section><h2>Health</h2>"
    if cov is None:
        return head + f'<p class="note">Health is {NA}.</p></section>'
    h = cov.get("health")
    if not h:
        return head + '<p class="note">Not measured: no runs export configured.</p></section>'
    stats = '<ul class="stats">' + "".join(
        f"<li>{_e(k)} <b>{int(h.get(k) or 0)}</b></li>" for k in ("up", "late", "down", "never", "unknown")) + "</ul>"
    order = {"down": 0, "late": 1}
    bad = sorted((el for el in model.get("elements") or [] if (el.get("metadata") or {}).get("health") in order),
                 key=lambda el: (order[el["metadata"]["health"]], str(el.get("id"))))
    if bad:
        rows = "".join(
            f'<tr><td>{_e(el.get("title") or el.get("id"))}<br><span class="code">{_e(el.get("id"))}</span></td>'
            f'<td class="bad">{_e(el["metadata"]["health"])}</td><td>{_when(el["metadata"].get("last_run")) if el["metadata"].get("last_run") else "never"}</td></tr>'
            for el in bad[:LIST_CAP * 2])
        table = ('<table><thead><tr><th scope="col">Job</th><th scope="col">State</th><th scope="col">Last run</th></tr>'
                 f"</thead><tbody>{rows}</tbody></table>{_more(len(bad), LIST_CAP * 2)}")
    else:
        table = '<p class="note">No job is down or late.</p>'
    return head + stats + table + "</section>"


def _sources_section(sources: dict) -> str:
    if not sources:
        return '<section><h2>Sources</h2><p class="note">No sources were read.</p></section>'
    ordered = sorted(sources.items(), key=lambda kv: (bool((kv[1] or {}).get("ok")), str(kv[0])))
    rows = []
    for name, info in ordered:
        info = info or {}
        ok = bool(info.get("ok"))
        status = '<span class="good">ok</span>' if ok else '<span class="bad">failed</span>'
        err = "" if ok else f'<br><span class="bad">{_e(info.get("error") or "no error recorded")}</span>'
        row_class = "" if ok else ' class="failed"'      # outside the f-string: Python 3.11 allows no backslash in one
        rows.append(f'<tr{row_class}><td class="code">{_e(name)}</td><td>{status}{err}</td>'
                    f'<td>{_e(info.get("count", 0))}</td></tr>')
    return ('<section><h2>Sources</h2><table><thead><tr><th scope="col">Source</th><th scope="col">Status</th>'
            f'<th scope="col">Items</th></tr></thead><tbody>{"".join(rows)}</tbody></table></section>')


def render(model: dict, project: str, map_href: str | None = None) -> str:
    """The report for one model.json as a single HTML document."""
    relations = model.get("relations") or []
    cov = model.get("coverage") or None
    counts = _trust_counts(relations)
    facts, total = sum(counts[k] for k in FACTS), len(relations)
    if cov and (cov.get("relations") or {}).get("total") is not None:
        rel = cov["relations"]
        facts, total = int(rel.get("facts") or 0), int(rel["total"])
    drift = sum(1 for d in model.get("drift") or [] if not d.get("accepted"))
    accepted = len(model.get("drift") or []) - drift
    blind = model.get("blind_spots")
    names = {el.get("id"): el.get("title") or el.get("id") for el in model.get("elements") or []}
    main = (_figures(cov, facts, total, drift, accepted) + _trust_section(relations)
            + _blind_section(blind) + _drift_section(model) + _runtime_section(cov, model, names)
            + _health_section(cov, model) + _sources_section(model.get("sources") or {}))
    legend = ("Solid is a fact (config, code, observed). Hatched is a claim (attested, declared). "
              "Facts are read from files or seen in traffic; claims are stated by a person.")
    return (f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta name="color-scheme" content="light dark"><title>{_e(project)}: Witnessmap report</title>'
            f"<style>{CSS}</style></head><body>"
            + _header(model, project, map_href, facts, total, drift, None if blind is None else len(blind))
            + f'<main><div class="wrap">{main}</div></main>'
            f'<footer><div class="wrap"><p>Generated by Witnessmap {_e(__version__)} · schema version '
            f'{_e(model.get("schema_version", "unknown"))}</p><p>{legend}</p></div></footer>'
            f"<script>{JS}</script></body></html>\n")
