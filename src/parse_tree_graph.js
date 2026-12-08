"use strict";

const report = JSON.parse(document.getElementById("report-data").textContent);
const viewport = document.getElementById("viewport");
const scene = document.getElementById("scene");
const canvas = document.getElementById("edges");
const context = canvas.getContext("2d");
const inspector = document.getElementById("inspector");
const unitSelect = document.getElementById("unit");
const zoomLevel = document.getElementById("zoom-level");
const visibleCount = document.getElementById("visible-count");
const fullTree = document.getElementById("full-tree");
const query = document.getElementById("query");
const popover = document.getElementById("search-popover");
const results = document.getElementById("search-results");
const status = document.getElementById("search-status");

const sourceRoot = -1;
const cardWidth = 166;
const cardHeight = 58;
const columnGap = 60;
const rowGap = 18;
const minZoom = 0.03;
const cardLimit = 600;
const overviewZoom = 0.28;
const children = report.nodes.map(node => node.groups.flat());
const opened = report.units.map(() => new Set([sourceRoot]));
const initialized = new Set();
const camera = {x: 0, y: 0, zoom: 1};
let unitIndex = 0;
let branch;
let selected = sourceRoot;
let positions = new Map();
let cards = new Map();
let paintRequest;
let focusTarget;
let drag;

function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
}

function button(text, action, className) {
    const node = element("button", text, className);
    node.type = "button";
    node.addEventListener("click", action);
    return node;
}

function currentUnit() { return report.units[unitIndex]; }
function openNodes() { return opened[unitIndex]; }
function nodeName(id) { return id === sourceRoot ? currentUnit().name : report.nodes[id].name; }
function childIds(id) { return id === sourceRoot ? currentUnit().roots : children[id]; }
function parentId(id) { return id === sourceRoot ? null : report.nodes[id].parent ?? sourceRoot; }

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
    const [first, end] = node.span;
    const unit = report.units[node.unit];
    const clipped = Math.min(end, first + limit);
    return unit.text.slice(utf16Offset(unit.astral, first), utf16Offset(unit.astral, clipped)) + (clipped < end ? "…" : "");
}

function diagramPositions() {
    const result = new Map();
    const pending = [{id: branch ?? sourceRoot, parent: null, depth: 0}];
    let row = 0;
    while (pending.length) {
        const item = pending.pop();
        item.children = openNodes().has(item.id) ? childIds(item.id) : [];
        item.x = item.depth * (cardWidth + columnGap);
        if (!item.children.length) item.y = row++ * (cardHeight + rowGap);
        result.set(item.id, item);
        for (let i = item.children.length - 1; i >= 0; i--) {
            pending.push({id: item.children[i], parent: item.id, depth: item.depth + 1});
        }
    }
    for (const item of [...result.values()].reverse()) {
        if (item.children.length) {
            item.y = (result.get(item.children[0]).y + result.get(item.children.at(-1)).y) / 2;
        }
    }
    return result;
}

function paint() {
    if (paintRequest !== undefined) return;
    paintRequest = requestAnimationFrame(() => {
        paintRequest = undefined;
        const {x, y, zoom} = camera;
        scene.style.transform = `translate(${x}px, ${y}px) scale(${zoom})`;
        const percent = zoom * 100;
        zoomLevel.value = (percent < 1 ? Number(percent.toPrecision(2)) : Math.round(percent)) + "%";
        const width = viewport.clientWidth;
        const height = viewport.clientHeight;
        const left = -x / zoom;
        const top = -y / zoom;
        const right = left + width / zoom;
        const bottom = top + height / zoom;
        const overview = positions.size > cardLimit && zoom < overviewZoom;
        const inView = item => item.x + cardWidth >= left && item.x <= right
            && item.y + cardHeight >= top && item.y <= bottom;
        if (positions.size > cardLimit) syncCards(item => !overview && inView(item));
        if (focusTarget !== undefined) {
            cards.get(focusTarget)?.focus({preventScroll: true});
            focusTarget = undefined;
        }
        if (!context) return;
        const ratio = window.devicePixelRatio || 1;
        if (canvas.width !== Math.round(width * ratio)) canvas.width = Math.round(width * ratio);
        if (canvas.height !== Math.round(height * ratio)) canvas.height = Math.round(height * ratio);
        context.resetTransform();
        context.clearRect(0, 0, canvas.width, canvas.height);
        context.setTransform(zoom * ratio, 0, 0, zoom * ratio, x * ratio, y * ratio);
        const ordinary = new Path2D();
        const active = new Path2D();
        for (const child of positions.values()) {
            if (child.parent === null) continue;
            const parent = positions.get(child.parent);
            const from = parent.x + cardWidth;
            const startY = parent.y + cardHeight / 2;
            const endY = child.y + cardHeight / 2;
            if (child.x < left || from > right || Math.max(startY, endY) < top || Math.min(startY, endY) > bottom) continue;
            const line = child.id === selected || parent.id === selected ? active : ordinary;
            const middle = from + columnGap / 2;
            line.moveTo(from, startY);
            line.bezierCurveTo(middle, startY, middle, endY, child.x, endY);
        }
        context.lineWidth = 1.4 / zoom;
        context.strokeStyle = getComputedStyle(canvas).color;
        context.stroke(ordinary);
        context.lineWidth = 2.5 / zoom;
        context.strokeStyle = getComputedStyle(viewport).color;
        context.stroke(active);
        if (overview) {
            context.fillStyle = context.strokeStyle;
            context.globalAlpha = 0.55;
            for (const item of positions.values()) {
                if (inView(item)) context.fillRect(item.x, item.y, Math.max(cardWidth, 1 / zoom), Math.max(cardHeight, 1 / zoom));
            }
            context.globalAlpha = 1;
        }
    });
}

function fitDiagram() {
    let width = 0;
    let height = 0;
    for (const item of positions.values()) {
        width = Math.max(width, item.x + cardWidth);
        height = Math.max(height, item.y + cardHeight);
    }
    camera.zoom = Math.min(1.15, Math.max(1, viewport.clientWidth - 48) / width,
        Math.max(1, viewport.clientHeight - 48) / height);
    camera.x = Math.max(24, (viewport.clientWidth - width * camera.zoom) / 2);
    camera.y = Math.max(24, (viewport.clientHeight - height * camera.zoom) / 2);
    paint();
}

function centerOn(id, minimumZoom = 0.8) {
    const item = positions.get(id);
    camera.zoom = Math.max(camera.zoom, minimumZoom);
    camera.x = viewport.clientWidth / 2 - (item.x + cardWidth / 2) * camera.zoom;
    camera.y = viewport.clientHeight / 2 - (item.y + cardHeight / 2) * camera.zoom;
    paint();
}

function zoomBy(factor, x = viewport.clientWidth / 2, y = viewport.clientHeight / 2) {
    const zoom = Math.max(Math.min(minZoom, camera.zoom), Math.min(2.8, camera.zoom * factor));
    const ratio = zoom / camera.zoom;
    camera.x = x - (x - camera.x) * ratio;
    camera.y = y - (y - camera.y) * ratio;
    camera.zoom = zoom;
    paint();
}

function field(list, label, value) {
    list.append(element("dt", label), element("dd", value));
}

function showInspector() {
    const id = selected;
    const count = childIds(id).length;
    const node = report.nodes[id];
    const match = node && report.matches[node.match];
    const meta = id === sourceRoot ? currentUnit().path : `#${id + 1} · ${count} ${count === 1 ? "child" : "children"}`;
    inspector.replaceChildren(element("h2", nodeName(id)), element("p", meta, "muted"));
    const nav = element("div", undefined, "inspector-nav");
    if (id !== sourceRoot) {
        const parent = parentId(id);
        nav.append(button("Parent · " + nodeName(parent), () => reveal(parent)));
        if (count && branch !== id) nav.append(button("Focus branch", () => {
            branch = id;
            openNodes().add(id);
            renderDiagram();
            fitDiagram();
            if (positions.size > cardLimit && camera.zoom < overviewZoom) centerOn(id);
            focusCard(id);
        }));
    }
    if (count) nav.append(button(openNodes().has(id) ? "Collapse children" : "Expand children", () => toggleChildren(id)));
    if (nav.childElementCount) inspector.append(nav);
    if (node) {
        const list = element("dl");
        if (match?.kind === "grammar") {
            field(list, "Grammar branch", `${match.component} · grammar.txt:${match.line} · alternative ${match.alternative} · expansion ${match.expansion}`);
            field(list, "Matched rule", match.rule);
            if (node.normalizedRule) field(list, "AST rule after normalization", node.normalizedRule);
        } else {
            const labels = {expression: "Expression parser", selector: "Selector parser", implicit: "Implicit parser node"};
            field(list, "Matched by", match ? labels[match.kind] : "Rule information unavailable");
            if (match) field(list, "Detail", match.rule);
        }
        if (node.start) field(list, "Start in source", address(node.start));
        if (node.end && address(node.end) !== address(node.start)) field(list, "Last character", address(node.end));
        if (node.span) field(list, "Normalized offsets", `[${node.span[0]}, ${node.span[1]})`);
        if (node.captures) field(list, "Captured values", JSON.stringify(node.captures));
        inspector.append(list);
        if (node.span) inspector.append(element("h3", "Normalized match"), element("pre", spanText(node) || "Empty match."));
    }
    if (!count) return;
    inspector.append(element("h3", "Direct children"));
    const groups = node?.groups ?? [childIds(id)];
    for (const [index, ids] of groups.entries()) {
        if (!ids.length) continue;
        if (groups.length > 1) inspector.append(element("p", "Group " + (index + 1), "muted"));
        const list = element("ul", undefined, "node-links");
        for (const child of ids) {
            const item = element("li");
            item.append(button(`#${child + 1} ${nodeName(child)}`, () => reveal(child), "node-link"));
            list.append(item);
        }
        inspector.append(list);
    }
}

function select(id) {
    cards.get(selected)?.setAttribute("aria-pressed", "false");
    selected = id;
    cards.get(id).setAttribute("aria-pressed", "true");
    inspector.scrollTop = 0;
    showInspector();
    paint();
}

function syncCards(include) {
    for (const [id, card] of cards) {
        const item = card.parentElement;
        if (include(positions.get(id)) || item.contains(document.activeElement)) continue;
        item.remove();
        cards.delete(id);
    }
    const fragment = document.createDocumentFragment();
    for (const position of positions.values()) {
        if (cards.has(position.id) || !include(position)) continue;
        const {id, x, y} = position;
        const node = report.nodes[id];
        const kind = report.matches[node?.match]?.kind;
        const item = element("div", undefined, "graph-node" + (kind ? " " + kind : ""));
        item.dataset.node = id === sourceRoot ? "source" : String(id + 1);
        item.style.left = x + "px";
        item.style.top = y + "px";
        const card = button(undefined, () => select(id), "graph-card");
        const preview = node?.span && spanText(node, 28).replace(/\s+/g, " ");
        const detail = id === sourceRoot ? "Source · " + childIds(id).length + " top-level nodes"
            : [`#${id + 1}`, preview || kind || address(node.start, true)].filter(Boolean).join(" · ");
        card.title = [nodeName(id), detail, address(node?.start, true)].filter(Boolean).join(" · ");
        card.append(element("span", nodeName(id), "node-name"), element("span", detail, "node-meta"));
        card.dataset.id = id;
        card.setAttribute("aria-pressed", String(id === selected));
        cards.set(id, card);
        item.append(card);
        if (childIds(id).length) {
            const isOpen = openNodes().has(id);
            const toggle = button(isOpen ? "−" : "+", () => toggleChildren(id), "node-disclosure");
            toggle.setAttribute("aria-label", `${isOpen ? "Collapse" : "Expand"} ${nodeName(id)} children`);
            toggle.setAttribute("aria-expanded", String(isOpen));
            item.append(toggle);
        }
        fragment.append(item);
    }
    scene.append(fragment);
}

function renderDiagram() {
    positions = diagramPositions();
    cards.clear();
    scene.replaceChildren();
    focusTarget = undefined;
    if (positions.size <= cardLimit) syncCards(() => true);
    fullTree.hidden = branch === undefined;
    const count = positions.size - Number(positions.has(sourceRoot));
    visibleCount.textContent = count + " visible " + (count === 1 ? "node" : "nodes");
    showInspector();
    paint();
}

function focusCard(id) {
    const card = cards.get(id);
    if (card) card.focus({preventScroll: true});
    else focusTarget = id;
}

function toggleChildren(id) {
    const previous = positions.get(id);
    if (openNodes().has(id)) openNodes().delete(id);
    else openNodes().add(id);
    selected = id;
    renderDiagram();
    const next = positions.get(id);
    camera.y += (previous.y - next.y) * camera.zoom;
    focusCard(id);
    paint();
}

function reveal(id) {
    const unit = id === sourceRoot ? unitIndex : report.nodes[id].unit;
    if (unit !== unitIndex) branch = undefined;
    unitSelect.value = unitIndex = unit;
    initialized.add(unit);
    const ancestors = [];
    for (let parent = parentId(id); parent !== null; parent = parentId(parent)) ancestors.push(parent);
    if (branch !== id && !ancestors.includes(branch)) branch = undefined;
    for (const parent of ancestors) openNodes().add(parent);
    selected = id;
    renderDiagram();
    inspector.scrollTop = 0;
    centerOn(id);
    focusCard(id);
}

function chooseUnit(index) {
    unitSelect.value = unitIndex = index;
    branch = undefined;
    const unit = currentUnit();
    const original = report.files.indexOf(unit.path);
    const preferred = unit.roots.find(id => report.nodes[id].start?.[0] === original) ?? unit.roots[0] ?? sourceRoot;
    selected = openNodes().has(sourceRoot) ? preferred : sourceRoot;
    if (!initialized.has(index) && selected !== sourceRoot) {
        let level = [selected];
        for (let depth = 0; depth < 3 && level.length && level.length <= 10; depth++) {
            for (const id of level) if (childIds(id).length) openNodes().add(id);
            level = level.flatMap(childIds);
        }
    }
    initialized.add(index);
    renderDiagram();
    fitDiagram();
    if (camera.zoom < 0.48) centerOn(selected, 0.72);
}

function search() {
    results.replaceChildren();
    const text = query.value.trim().toLowerCase();
    popover.hidden = !text;
    if (!text) return;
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
        entry.append(button(`#${id + 1} ${node.name}` + (node.start ? " · " + address(node.start, true) : ""), () => {
            popover.hidden = true;
            reveal(id);
        }));
        results.append(entry);
    }
    status.textContent = count + " matching " + (count === 1 ? "node" : "nodes") + (count > 50 ? " · showing the first 50" : "");
}

for (const [index, unit] of report.units.entries()) unitSelect.add(new Option(unit.name, index));
unitSelect.addEventListener("change", () => chooseUnit(Number(unitSelect.value)));
query.addEventListener("input", search);
query.addEventListener("focus", search);
document.addEventListener("pointerdown", event => { if (!query.closest(".search").contains(event.target)) popover.hidden = true; });
query.closest(".search").addEventListener("keydown", event => {
    if (event.key === "Escape") {
        query.focus();
        popover.hidden = true;
    } else if (event.key === "Enter" && event.target === query && !popover.hidden) {
        results.querySelector("button")?.click();
    }
});

document.getElementById("expand-all").addEventListener("click", () => {
    for (const [index, nodes] of opened.entries()) {
        nodes.add(sourceRoot);
        initialized.add(index);
    }
    for (const [id, node] of report.nodes.entries()) {
        if (children[id].length) opened[node.unit].add(id);
    }
    branch = undefined;
    renderDiagram();
    fitDiagram();
    if (positions.size > cardLimit && camera.zoom < overviewZoom) centerOn(selected);
});
document.getElementById("collapse").addEventListener("click", () => {
    openNodes().clear();
    openNodes().add(sourceRoot);
    selected = branch ?? sourceRoot;
    renderDiagram();
    fitDiagram();
});
fullTree.addEventListener("click", () => { branch = undefined; reveal(selected); });
document.getElementById("fit").addEventListener("click", fitDiagram);
document.getElementById("zoom-out").addEventListener("click", () => zoomBy(1 / 1.24));
document.getElementById("zoom-in").addEventListener("click", () => zoomBy(1.24));

viewport.addEventListener("wheel", event => {
    event.preventDefault();
    const rect = viewport.getBoundingClientRect();
    zoomBy(event.deltaY < 0 ? 1.16 : 1 / 1.16, event.clientX - rect.left, event.clientY - rect.top);
}, {passive: false});
viewport.addEventListener("pointerdown", event => {
    if (event.button !== 0 || event.target.closest("button")) return;
    drag = {id: event.pointerId, x: event.clientX - camera.x, y: event.clientY - camera.y};
    viewport.setPointerCapture(event.pointerId);
    viewport.classList.add("dragging");
});
viewport.addEventListener("pointermove", event => {
    if (drag?.id !== event.pointerId) return;
    camera.x = event.clientX - drag.x;
    camera.y = event.clientY - drag.y;
    paint();
});
viewport.addEventListener("lostpointercapture", event => {
    if (drag?.id !== event.pointerId) return;
    drag = undefined;
    viewport.classList.remove("dragging");
});
viewport.addEventListener("keydown", event => {
    const item = positions.get(Number(event.target.dataset.id));
    if (!item) return;
    let next;
    if (event.key === "ArrowLeft") next = item.parent;
    else if (event.key === "ArrowRight") {
        next = item.children[0];
        if (next === undefined && childIds(item.id).length) toggleChildren(item.id);
    } else if (event.key === "ArrowUp" || event.key === "ArrowDown") {
        const siblings = positions.get(item.parent)?.children ?? [];
        next = siblings[siblings.indexOf(item.id) + (event.key === "ArrowUp" ? -1 : 1)];
    } else return;
    event.preventDefault();
    if (next !== null && next !== undefined) reveal(next);
});

new ResizeObserver(paint).observe(viewport);
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", paint);
chooseUnit(0);
