"""Offline HTML viewer shared by yc parse-tree and the browser classroom."""

from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path


_SCRIPT_TEXT_ESCAPE = str.maketrans({c: f"\\u{ord(c):04x}" for c in "<>&\u2028\u2029"})


def _hash(text):
    return b64encode(sha256(text.encode("utf-8")).digest()).decode("ascii")


def _script_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).translate(_SCRIPT_TEXT_ESCAPE)


def viewer_template():
    """Only the JSON data slot changes between files. Both safe hashes stay constant."""
    base = Path(__file__).parent
    style = (base / "parse_tree_graph.css").read_text(encoding="utf-8")
    explain = (base / "parse_tree_explain.js").read_text(encoding="utf-8")
    grammar = (base / "frontend/grammar.txt").read_text(encoding="utf-8")
    graph = (base / "parse_tree_graph.js").read_text(encoding="utf-8")
    script = f'"use strict";\nconst grammarText = {_script_json(grammar)};\n{explain}\n{graph}'
    style_hash, script_hash = _hash(style), _hash(script)
    template = f'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{style_hash}'; script-src 'sha256-{script_hash}'; base-uri 'none'; form-action 'none'">
<title>Y 语法树</title>
<style>{style}</style>
</head>
<body>
<header>
  <h1>Y 语法树</h1>
  <p id="summary"></p>
</header>
<main>
  <details class="diagnostic" open hidden><summary>语法识别未完成 · Incomplete parse</summary><pre></pre></details>
  <nav id="views" aria-label="文件视图">
    <button data-mode="graph" aria-pressed="true">交互树图</button>
    <button data-mode="text" aria-pressed="false">文本树</button>
    <button data-mode="json" aria-pressed="false">节点 JSON</button>
    <button data-mode="grammar" aria-pressed="false">grammar.txt</button>
    <button id="download-view" hidden>下载文件</button>
  </nav>
  <div class="toolbar">
    <label for="unit">解析单元<select id="unit"></select></label>
    <div class="search">
      <label for="query">查找节点<input type="search" id="query" placeholder="节点、中文名称、源码或 #编号" autocomplete="off"></label>
      <div id="search-popover" hidden>
        <p id="search-status" role="status"></p>
        <ol id="search-results" aria-label="搜索结果"></ol>
      </div>
    </div>
    <div class="controls" role="group" aria-label="图形控制">
      <button id="zoom-out" type="button" aria-label="缩小">−</button>
      <output id="zoom-level" aria-label="缩放比例"></output>
      <button id="zoom-in" type="button" aria-label="放大">+</button>
      <button id="fit" type="button">适应窗口</button>
      <button id="expand-all" type="button">全部展开</button>
      <button id="collapse" type="button">收起分支</button>
      <button id="full-tree" type="button" hidden>返回整棵树</button>
    </div>
  </div>
  <div class="workspace">
    <section class="diagram-panel" aria-labelledby="diagram-title">
      <div class="panel-header">
        <div><h2 id="diagram-title">语法树</h2><p>点节点查看解读，用 + 和 − 展开或折叠。</p></div>
        <p id="visible-count"></p>
      </div>
      <div id="viewport" tabindex="0" aria-label="语法树。拖动空白处平移，方向键切换节点。">
        <canvas id="edges" aria-hidden="true"></canvas>
        <div id="scene"></div>
      </div>
      <div class="panel-footer">
        <span>拖动平移 · 滚轮缩放</span>
        <span class="legend"><span class="grammar">语法</span><span class="expression">表达式</span><span class="selector">选择器</span><span class="implicit">补入</span></span>
        <a class="details-link" href="#inspector">查看解读 ↓</a>
      </div>
    </section>
    <section id="file-panel" hidden aria-label="文件预览">
      <h2 id="file-name"></h2>
      <p id="file-help"></p>
      <div id="file-lines" tabindex="0"></div>
    </section>
    <aside id="inspector" aria-label="节点解读"></aside>
  </div>
  <noscript>请开启 JavaScript 查看这份离线报告。</noscript>
</main>
<script id="report-data" type="application/json">__Y_TREE_DATA__</script>
<script>{script}</script>
</body>
</html>
'''
    return template, style_hash, script_hash, explain


def render(source_name, report):
    template, _, _, _ = viewer_template()
    return template.replace("__Y_TREE_DATA__", _script_json(dict(report, sourceName=source_name)))
