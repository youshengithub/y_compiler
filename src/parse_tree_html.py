"""Offline HTML viewer for data emitted by ``yc parse-tree``."""

from base64 import b64encode
from hashlib import sha256
from html import escape
import json
from pathlib import Path


_SCRIPT_TEXT_ESCAPE = str.maketrans({c: f"\\u{ord(c):04x}" for c in "<>&\u2028\u2029"})


def _hash(text):
    return b64encode(sha256(text.encode("utf-8")).digest()).decode("ascii")


def render(source_name, report):
    style = Path(__file__).with_name("parse_tree_graph.css").read_text(encoding="utf-8")
    script = Path(__file__).with_name("parse_tree_graph.js").read_text(encoding="utf-8")
    payload = json.dumps(report, ensure_ascii=False, separators=(",", ":")).translate(_SCRIPT_TEXT_ESCAPE)
    diagnostic = report["diagnostic"]
    status = (f'<details class="diagnostic" open><summary>Incomplete parse</summary><pre>{escape(diagnostic)}</pre></details>'
              if diagnostic is not None else "")
    return f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{_hash(style)}'; script-src 'sha256-{_hash(script)}'; base-uri 'none'; form-action 'none'">
<title>{escape(source_name)} · Y parse tree</title>
<style>{style}</style>
</head>
<body>
<header>
  <h1>Y parse tree</h1>
  <p>{escape(source_name)} · {len(report["units"])} parsed units · {len(report["nodes"])} nodes</p>
</header>
<main>
  {status}
  <div class="toolbar">
    <label for="unit">Parsed unit<select id="unit"></select></label>
    <div class="search">
      <label for="query">Find nodes<input type="search" id="query" placeholder="Node, rule, location or #ID" autocomplete="off"></label>
      <div id="search-popover" hidden>
        <p id="search-status" role="status"></p>
        <ol id="search-results" aria-label="Search results"></ol>
      </div>
    </div>
    <div class="controls" role="group" aria-label="Diagram controls">
      <button id="zoom-out" type="button" aria-label="Zoom out">−</button>
      <output id="zoom-level" aria-label="Zoom level"></output>
      <button id="zoom-in" type="button" aria-label="Zoom in">+</button>
      <button id="fit" type="button">Fit diagram</button>
      <button id="expand-all" type="button">Expand all</button>
      <button id="collapse" type="button">Collapse branches</button>
      <button id="full-tree" type="button" hidden>Return to full tree</button>
    </div>
  </div>
  <div class="workspace">
    <section class="diagram-panel" aria-labelledby="diagram-title">
      <div class="panel-header">
        <div><h2 id="diagram-title">Syntax diagram</h2><p>Click a node to inspect it. Use + to open its children.</p></div>
        <p id="visible-count"></p>
      </div>
      <div id="viewport" tabindex="0" aria-label="Parse tree graph. Drag empty space to pan. Use arrow keys on a node to navigate.">
        <canvas id="edges" aria-hidden="true"></canvas>
        <div id="scene"></div>
      </div>
      <div class="panel-footer">
        <span>Drag empty space to pan · Scroll to zoom</span>
        <span class="legend"><span class="grammar">Grammar</span><span class="expression">Expression</span><span class="selector">Selector</span><span class="implicit">Implicit</span></span>
        <a class="details-link" href="#inspector">Selected node details ↓</a>
      </div>
    </section>
    <aside id="inspector" aria-label="Selected node details"></aside>
  </div>
  <noscript>The diagram needs local JavaScript to display nodes.</noscript>
</main>
<script id="report-data" type="application/json">{payload}</script>
<script>{script}</script>
</body>
</html>
'''
