"""Offline HTML viewer for data emitted by ``yc parse-tree``."""

from base64 import b64encode
from hashlib import sha256
from html import escape
import json


_STYLE = """
:root { color-scheme: light dark; --accent: light-dark(#005caf, #8bc7ff); --line: light-dark(#c6cdd4, #46515c); }
* { box-sizing: border-box; }
body { margin: 0 auto; padding: clamp(14px, 4vw, 42px); max-width: 73rem; font: 15px/1.45 system-ui,sans-serif; }
h1, h2, h3, p { margin: 0 0 .55rem; }
h1 { font-size: clamp(23px, 4vw, 38px); }
h2 { font-size: 18px; }
h3 { font-size: 15px; }
header { margin-bottom: 1.25rem; border-bottom: 1px solid var(--line); padding-bottom: .85rem; }
code, pre { font-family: ui-monospace, Consolas, monospace; }
.muted { opacity: .8; overflow-wrap: anywhere; }
.controls { display: flex; flex-wrap: wrap; align-items: end; gap: .55rem; }
label { display: grid; gap: .25rem; }
button, input { font: inherit; padding: .35rem .55rem; border: 1px solid var(--line); border-radius: 4px; }
input { width: min(20rem, 80vw); }
button, summary { cursor: pointer; }
summary { overflow-wrap: anywhere; padding: .35rem .3rem; }
summary:hover { color: var(--accent); }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.source { margin: .85rem 0; border: 1px solid var(--line); border-radius: 6px; padding: .4rem; }
.node { margin: .2rem 0; border-left: 2px solid var(--line); padding-left: clamp(3px, .6vw, 10px); }
.node[open] { border-left-color: var(--accent); }
.node:has(> summary:focus) > summary { color: var(--accent); }
.detail { padding: .55rem .35rem; }
.child-group { margin-top: .45rem; }
.child-label { color: var(--accent); font-size: .85rem; }
dl { display: grid; grid-template-columns: minmax(7rem, 10rem) minmax(0, 1fr); gap: .25rem .6rem; margin: 0 0 .55rem; }
dd { margin: 0; overflow-wrap: anywhere; }
pre { margin: 0 0 .6rem; white-space: pre-wrap; overflow-wrap: anywhere; max-height: 18rem; overflow: auto; padding: .45rem; background: light-dark(#f3f5f7, #202934); border-radius: 4px; }
.diagnostic { padding: .7rem; border: 1px solid light-dark(#a73216,#ff997b); border-radius: 5px; margin-bottom: 1rem; }
#search-results { list-style: none; padding: 0; max-height: 17rem; overflow: auto; }
#search-results li { margin: .25rem 0; }
#search-results button { text-align: left; overflow-wrap: anywhere; max-width: 100%; }
"""

_SCRIPT = r"""
"use strict";
const report = JSON.parse(document.getElementById("report-data").textContent);
const tree = document.getElementById("tree");
const query = document.getElementById("query");
const results = document.getElementById("search-results");
const status = document.getElementById("search-status");
const rendered = new Map();
const roots = [];

function element(tag, content, className) {
    const node = document.createElement(tag);
    if (content !== undefined) node.textContent = content;
    if (className) node.className = className;
    return node;
}

function address(place, basename = false) {
    if (!place) return "";
    const [file, line, column] = place;
    const path = report.files[file];
    return (basename ? path.split(/[/\\]/).at(-1) : path) + ":" + line + (column === null ? "" : ":" + column);
}

function utf16Offset(astral, offset) {
    let lower = 0;
    let upper = astral.length;
    while (lower < upper) {
        const middle = (lower + upper) >> 1;
        if (astral[middle] < offset) lower = middle + 1;
        else upper = middle;
    }
    return offset + lower;
}

function spanText(node, limit = Infinity) {
    if (!node.span) return "";
    const [first, end] = node.span;
    const clip = Math.min(end, first + limit);
    const unit = report.units[node.unit];
    return unit.text.slice(utf16Offset(unit.astral, first), utf16Offset(unit.astral, clip)) + (clip < end ? "…" : "");
}

function field(list, label, value) {
    list.append(element("dt", label), element("dd", value));
}

function disclosure(summary, className, populate) {
    const box = element("details", undefined, className);
    box.append(summary);
    let built = false;
    function build() {
        if (built) return;
        built = true;
        box.append(populate());
    }
    box.addEventListener("toggle", () => { if (box.open) build(); });
    return { box, build };
}

function details(identity) {
    const node = report.nodes[identity];
    const match = report.matches[node.match];
    const summary = element("summary");
    const count = node.groups.reduce((sum, group) => sum + group.length, 0);
    const preview = spanText(node, 48).replace(/\s+/g, " ");
    summary.append(element("strong", node.name), element("span", [" #" + (identity + 1), count === 1 ? "1 child" : count + " children",
        address(node.start, true), preview].filter(Boolean).join(" · "), "muted"));
    const item = disclosure(summary, "node", () => {
        const panel = element("div", undefined, "detail");
        const list = element("dl");
        if (match?.kind === "grammar") {
            field(list, "Grammar branch", `${match.component} · grammar.txt:${match.line} · alternative ${match.alternative} · expansion ${match.expansion}`);
            field(list, "Matched rule", match.rule);
            if (node.normalizedRule) field(list, "AST rule after normalization", node.normalizedRule);
        } else {
            const labels = { expression: "Expression parser", selector: "Selector parser", implicit: "Implicit parser node" };
            field(list, "Matched by", match ? labels[match.kind] : "Rule information unavailable");
            if (match) field(list, "Detail", match.rule);
        }
        if (node.start) field(list, "Start in source", address(node.start));
        if (node.end && address(node.end) !== address(node.start)) field(list, "Last character in source", address(node.end));
        if (node.span) field(list, "Normalized offsets", `[${node.span[0]}, ${node.span[1]})`);
        if (node.captures) field(list, "Captured values", JSON.stringify(node.captures));
        panel.append(list);
        if (node.span) {
            panel.append(element("h3", "Normalized match"));
            const matchText = spanText(node);
            panel.append(element(matchText ? "pre" : "p", matchText || "Empty match."));
        }
        if (count) {
            panel.append(element("h3", "Direct children"));
            const children = element("div", undefined, "children");
            for (const [index, ids] of node.groups.entries()) {
                if (!ids.length) continue;
                const group = element("div", undefined, "child-group");
                if (node.groups.length > 1) group.append(element("div", "Group " + (index + 1), "child-label"));
                for (const child of ids) group.append(details(child));
                children.append(group);
            }
            panel.append(children);
        }
        return panel;
    });
    item.box.dataset.node = identity + 1;
    rendered.set(identity, item);
    return item.box;
}

for (const unit of report.units) {
    const summary = element("summary");
    summary.append(element("strong", unit.name), element("span", ` · ${unit.roots.length} top-level nodes`, "muted"));
    const item = disclosure(summary, "source", () => {
        const body = element("div");
        body.append(element("p", unit.path, "muted"));
        for (const id of unit.roots) body.append(details(id));
        if (!unit.roots.length) body.append(element("p", "No top-level nodes."));
        return body;
    });
    roots.push(item);
    tree.append(item.box);
}
roots[0].box.open = true;
roots[0].build();

function reveal(identity) {
    const path = [];
    for (let id = identity; id !== null; id = report.nodes[id].parent) path.push(id);
    const root = roots[report.nodes[identity].unit];
    root.box.open = true;
    root.build();
    for (const id of path.reverse()) {
        const item = rendered.get(id);
        item.box.open = true;
        item.build();
    }
    const summary = rendered.get(identity).box.firstElementChild;
    summary.focus({preventScroll: true});
    summary.scrollIntoView({block: "center"});
}

document.getElementById("collapse").addEventListener("click", () => {
    for (const item of rendered.values()) item.box.open = false;
});

function search() {
    results.replaceChildren();
    const text = query.value.trim().toLowerCase();
    if (!text) {
        status.textContent = "";
        return;
    }
    let count = 0;
    const byId = /^#\d+$/.test(text);
    for (const [id, node] of report.nodes.entries()) {
        const match = report.matches[node.match];
        const matches = byId ? id + 1 === Number(text.slice(1))
            : [node.name, match?.component, match?.rule, address(node.start)].join(" ").toLowerCase().includes(text);
        if (!matches) continue;
        count++;
        if (count > 50) continue;
        const entry = element("li");
        const result = element("button", `#${id + 1} ${node.name}` + (node.start ? " · " + address(node.start, true) : ""));
        result.type = "button";
        result.addEventListener("click", () => reveal(id));
        entry.append(result);
        results.append(entry);
    }
    status.textContent = count + " matching nodes" + (count > 50 ? " · showing the first 50" : "");
}
query.addEventListener("input", search);
"""


_SCRIPT_TEXT_ESCAPE = str.maketrans({c: f"\\u{ord(c):04x}" for c in "<>&\u2028\u2029"})


def _hash(text):
    return b64encode(sha256(text.encode("utf-8")).digest()).decode("ascii")


def render(source_name, report):
    payload = json.dumps(report, ensure_ascii=False, separators=(",", ":")).translate(_SCRIPT_TEXT_ESCAPE)
    diagnostic = report["diagnostic"]
    status = (f'<section class="diagnostic"><h2>Incomplete parse</h2><pre>{escape(diagnostic)}</pre></section>'
              if diagnostic is not None else "")
    return f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{_hash(_STYLE)}'; script-src 'sha256-{_hash(_SCRIPT)}'; base-uri 'none'; form-action 'none'">
<title>{escape(source_name)} · Y parse tree</title>
<style>{_STYLE}</style>
</head>
<body>
<header>
  <h1>Y parse tree</h1>
  <p>{escape(source_name)} · {len(report["units"])} parsed units · {len(report["nodes"])} nodes</p>
  <p class="muted">Expand a node to read its rule and children. Locations refer to original files. Matched text and offsets use the parser's normalized input.</p>
</header>
<main>
{status}
<div class="controls">
  <label for="query">Find nodes<input type="search" id="query" placeholder="Node name, rule, location or #ID"></label>
  <button id="collapse" type="button">Collapse nodes</button>
</div>
<p id="search-status" role="status"></p>
<ol id="search-results" aria-label="Search results"></ol>
<div id="tree" aria-label="Parsed sources"></div>
<noscript>The tree needs local JavaScript to expand nodes.</noscript>
</main>
<script id="report-data" type="application/json">{payload}</script>
<script>{_SCRIPT}</script>
</body>
</html>
'''
