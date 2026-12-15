"use strict";

/* tree-viewer */

const lessons = JSON.parse(document.getElementById("lesson-data").textContent);
const byId = id => document.getElementById(id);
const view = byId("stage-content");
const info = byId("info");
const options = byId("options");
const stages = [
    ["预处理", "预处理后的源码", "编译器读到了什么？", "预处理器展开宏和包含文件，去掉注释，规范化空白。下方的末端节点来自语法识别器，点击可查看它们的规则。"],
    ["语法树", "语法树", "表达式是怎么分组的？", "连线表示包含关系。选一个节点，查看它匹配了哪条规则。精简视图隐藏空白和部分单子节点，完整视图保留识别器的原始层次。"],
    ["语义分析", "类型与作用域", "名字如何对应内存？", "编译器先确定类型，再安排存储位置。全局变量从全局区起点计数，局部变量相对于当前栈帧的基址计数。不同函数可以复用同一个偏移。"],
    ["中间表示", "IR 指令", "一行源码对应几条指令？", "PC 是从 0 开始的指令编号。浅紫色标出同一行的指令，深紫边框表示当前指令。跳转偏移量加上当前 PC，就是目标位置。"],
    ["虚拟机", "VM 执行回放", "程序运行时发生了什么？", "下一步执行一条指令，走一行停在同一行的最后一条连续指令。绿色标出本条指令后变化或出现的值。点变量追踪它的变化，点指令看下一次执行。"],
    ["原生 C", "IR 到 C 代码", "同一条指令如何生成 C？", "原生后端直接翻译同一份 IR。每块显示该指令实际生成的 C 语句。C 编译器再把生成的代码与 Y 运行库编译、链接为原生程序。"]
];
const opNotes = {
    IN: "读入一个字符的 Unicode 码点，读到输入末尾时得到 -1。",
    CHECKIDX: "检查下标是否从 0 开始且小于数组长度。越界会停止执行。",
    SLICE: "验证数组区间。EAX 得到切片的起始地址，EBX 得到元素数，原数组没有被复制。",
    SEA: "把值写入左侧地址指向的内存槽。通过引用修改变量时，留意原槽的变化。",
    THOLD: "把新文本交给当前作用域管理，EAX 得到可使用的文本视图。",
    TDROP: "释放这个槽持有的文本，并把槽清零。",
    I2F: "把整数转换为双精度实数。", OUTF64: "把双精度实数转换为十进制文本并输出。",
    AND: "对两个整数按位求与。", RF: "翻转 EFG 的真假状态。例如，等于的判断翻转后就表示不等于。",
    HOST: "请求指定编号的宿主服务。课堂中的 112 用于在内存中复制数组元素。",
    FDIV: "执行实数除法，结果可以包含小数。", FGREATER: "比较两个实数。左边较大时 EFG 为 0。",
    ADDR: "取得变量所在的内存槽地址。", LEA: "读取地址指向的内存槽。", CLEAR: "将连续的内存槽清零。",
    TLEN: "按 Unicode 码点计算文本长度。", TJOIN: "依次连接左右两段文本。", TSLICE: "按起点和长度截取文本。",
    ALLOC: "为当前栈帧预留空间。观察栈顶 ESP 的变化。",
    MOV: "把右边的值写入左边的寄存器或内存槽。", MUL: "把左边的值乘以右边的值，结果写回左边。",
    ADD: "把两个操作数相加，结果写回左边。", SUB: "从左边减去右边，结果写回左边。",
    DIV: "用左边的整数除以右边的整数，商向下取整。", MOD: "求余数，结果写回左边。",
    OUTNUM: "把整数写入输出流。", OUT: "把数值作为 Unicode 码点输出。", TOUT: "输出文本。",
    PUSH: "把值写入栈顶，再将 ESP 加 1。", POP: "取出栈顶的值并写到目标位置。",
    FRAME: "在栈上保存调用者的状态，为返回地址留出一个槽，并把 ETP 指向新帧。",
    CALL: "记录下一条指令的地址，切换 EBP，跳到被调函数。", RET: "恢复调用者的栈顶和基址，跳回保存的返回地址。",
    JMP: "无条件跳转。", JPIF: "EFG 为 1 时跳转。Y 的比较指令在条件不成立时置 1。",
    JPNIF: "EFG 为 0 时跳转。Y 的比较指令在条件成立时置 0。",
    NOP: "空操作。它可以保留可跳转的位置。", EXIT: "结束程序，返回退出码。", TEXT: "把文本常量的句柄写入 EAX。"
};
for (const op of ["LE", "GE", "LESS", "GREATER", "EQUAL"]) {
    opNotes[op] = "比较两个操作数。条件成立时 EFG 为 0，不成立时为 1。";
}
const symbols = { ADD: "+", SUB: "−", MUL: "×", DIV: "÷", MOD: "%", EQUAL: "=", DIM: "声明",
    RETURN: "返回", FUNC: "函数", CALL: "调用", WHILE: "循环", IF: "条件", JUDGE: "比较", OUTNUM: "输出" };
const wrappers = new Set(["SENTENCE", "VALUE", "OP", "OPN", "UNARY", "COND", "LOGICAL_AND", "COND_ATOM", "FUNCNAME"]);
let lesson, tree, characters, lines, anchors, visits, selectedLine, selectedNode, pc, step, timer;
let stage = 1;
let compact = true;
let wholeTree = false;
let allIr = false;
let speed = 1;
let playingRounds = false;
let focusedFrame = null;
let focusedSlot = null;
const expandedFrameVariables = new Set();
let liveLab;
const folded = new Set();

function element(tag, text, className) {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    if (className) item.className = className;
    return item;
}
function button(text, action, className) {
    const item = element("button", text, className);
    item.type = "button";
    item.addEventListener("click", action);
    return item;
}
function option(text, action, pressed) {
    const item = button(text, action);
    if (pressed !== undefined) item.setAttribute("aria-pressed", String(pressed));
    options.append(item);
    return item;
}
function snippet(id) {
    const span = tree.nodes[id].span;
    if (!span) return "";
    const [start, end] = span;
    return characters.slice(start, Math.min(end, start + 120)).join("") + (end - start > 120 ? "…" : "");
}
function nodeLine(node) {
    return node.start && node.start[0] === tree.entry ? node.start[1] : null;
}
function markSource(line) {
    if (line !== selectedLine) selectedNode = null;
    selectedLine = line;
    const old = byId("lines").querySelector('[aria-pressed="true"]');
    if (old) old.setAttribute("aria-pressed", "false");
    const active = byId("lines").children[line - 1];
    liveLab?.highlight?.(line);
    byId("source-position").textContent = active ? "第 " + line + " 行" : "编译器生成";
    if (active) {
        active.setAttribute("aria-pressed", "true");
        reveal(byId("lines"), active);
    }
}
function reveal(box, child) {
    const bounds = box.getBoundingClientRect();
    const area = child.getBoundingClientRect();
    if (area.top < bounds.top || area.bottom > bounds.bottom) {
        box.scrollTop += area.top - bounds.top - (bounds.height - area.height) / 2;
    }
    if (area.left < bounds.left || area.right > bounds.right) {
        box.scrollLeft += area.left - bounds.left - (bounds.width - area.width) / 2;
    }
}
function codeLine(line) {
    const fragment = document.createDocumentFragment();
    const parts = line.split(/(\/\/.*|"(?:\\.|[^"\\])*"|#\w+|\b(?:auto|let|int|text|real|bool|void|if|else|while|for|in|return|true|false|class|struct|const)\b|\b\d+\b|\b\w+(?=\s*\())/g);
    parts.forEach((part, i) => {
        if (i % 2 === 0) fragment.append(part);
        else {
            let kind = "kw";
            if (part.startsWith("//")) kind = "comment";
            else if (/^["\d]/.test(part)) kind = "lit";
            else if (/^\s*\(/.test(parts[i + 1])) kind = "fn";
            fragment.append(element("span", part, kind));
        }
    });
    return fragment;
}
function selectLine(line) {
    stop();
    if (stage === 4 && lesson.vm) {
        const index = lesson.vm.steps.findIndex(event => {
            const row = lesson.ir[event.pc];
            return row.entry && row.line === line;
        });
        if (index >= 0) {
            showStep(index + 1);
            return;
        }
        info.replaceChildren(element("p", "第 " + line + " 行没有已录制的指令。时间轴仍停在上一次查看的位置。", "hint"));
        return;
    }
    markSource(line);
    selectedNode = null;
    pc = anchors.get(line)?.[0] ?? null;
    if (stage === 1) folded.clear();
    draw();
}
function onLine(address) {
    const row = lesson.ir[address];
    return row?.entry && row.line === selectedLine;
}
function choose(index, variant = false, nextStage = null, result = null) {
    stop();
    selector.value = String(index);
    const original = lessons[index];
    const sample = variant ? original.variant : original;
    lesson = result ?? sample;
    if (result) {
        lesson.algorithm = sample.algorithm;
        if (!result.error) lesson.focus = sample.focus;
        if (result.error || result.vm?.error) lesson.expectedError = sample.expectedError;
    }
    tree = lesson.tree;
    characters = Array.from(tree?.units[0].text || "");
    lines = lesson.source.split("\n");
    if (lines.at(-1) === "") lines.pop();
    anchors = new Map();
    visits = new Map();
    lesson.ir.forEach((row, i) => {
        if (!row.entry) return;
        if (!anchors.has(row.line)) anchors.set(row.line, []);
        anchors.get(row.line).push(i);
    });
    lesson.vm?.steps.forEach((event, i) => {
        if (!visits.has(event.pc)) visits.set(event.pc, []);
        visits.get(event.pc).push(i + 1);
    });
    const source = byId("lines");
    source.replaceChildren();
    lines.forEach((line, i) => {
        const item = button(undefined, () => selectLine(i + 1), "line");
        const code = element("span");
        code.append(codeLine(line));
        item.append(element("span", i + 1, "ln"), code);
        item.setAttribute("aria-label", "第 " + (i + 1) + " 行 " + line);
        source.append(item);
    });
    byId("filename").textContent = lesson.file;
    const experiment = byId("experiment");
    experiment.hidden = !original.variant;
    experiment.textContent = variant ? "恢复原例 ↺" : original.experiment;
    experiment.onclick = () => choose(index, !variant, stage);
    const comparison = byId("comparison");
    comparison.hidden = !variant;
    if (variant) {
        comparison.replaceChildren(element("strong", "两次编译的差异"),
            element("pre", original.before + "  →  " + original.after));
    }
    if (variant && original.vm && lesson.vm) {
        const code = item => item.ir.filter(row => row.entry && row.line === item.focus).map(row => row.code);
        const before = code(original), after = code(lesson);
        for (let i = 0; i < Math.max(before.length, after.length); i++) {
            if (before[i] !== after[i]) comparison.append(element("pre", (before[i] || "∅") + "  →  " + (after[i] || "∅")));
        }
        if (!original.vm.stopped && !lesson.vm.stopped && !lesson.vm.error && lesson.vm.paused === undefined) {
            comparison.append(element("p", "执行步数 " + original.vm.steps.length + " → " + lesson.vm.steps.length +
                "　输出 " + original.vm.output + " → " + lesson.vm.output));
        }
    }
    if (lesson.expectedError) comparison.append(element("p", lesson.expectedError === "compile"
        ? "对照实验在编译时停止。请查看上方诊断。" : "对照实验在运行时停止。可以回看出错之前的状态。"));
    const diagnostic = byId("diagnostic");
    const warnings = [lesson.error, ...lesson.warnings, lesson.vm?.error, lesson.vm?.stopped].filter(Boolean);
    diagnostic.hidden = warnings.length === 0;
    diagnostic.textContent = (lesson.expectedError ? "找错练习 · 以下是故意触发的诊断\n" : "") + warnings.join("\n");
    diagnostic.scrollTop = 0;
    byId("challenge").replaceChildren();
    showCourse(index, original, variant);
    folded.clear();
    step = liveLab?.selected(index, !!result) ?? 0;
    if (original.key && lesson.algorithm && !result) step = visits.get(lesson.algorithm.pc)?.[0] ?? 0;
    compact = true;
    wholeTree = false;
    watched = null;
    focusedFrame = focusedSlot = null;
    expandedFrameVariables.clear();
    allIr = false;
    markSource(lesson.focus ?? lesson.types[0]?.line ?? anchors.keys().next().value ?? 1);
    selectedNode = null;
    pc = anchors.get(selectedLine)?.[0] ?? null;
    go(lesson.error && !tree ? 0 : nextStage ?? (lesson.algorithm ? 4 : 1));
}
function go(index, address) {
    stop();
    stage = index;
    if (address !== undefined) pc = address;
    if (stage === 4 && lesson.vm && address !== undefined) {
        step = visits.get(address)?.[0] ?? 0;
    }
    const tabs = byId("stages").querySelectorAll(".stage");
    tabs.forEach((tab, i) => {
        if (i === stage) tab.setAttribute("aria-current", "step");
        else tab.removeAttribute("aria-current");
    });
    reveal(byId("stages"), tabs[stage]);
    byId("prev").disabled = stage === 0;
    byId("next").textContent = stage === stages.length - 1 ? "回到预处理 ↺" : stages[stage + 1][0] + " →";
    byId("route").textContent = stage > 3 ? "同一份 IR 分别通往虚拟机与原生 C 后端" : "源码  →  前端  →  IR  →  虚拟机 / 原生 C";
    draw();
}
function draw() {
    view.replaceChildren();
    info.replaceChildren();
    options.replaceChildren();
    const [, title, question, explanation] = stages[stage];
    byId("view-title").textContent = title;
    byId("question").textContent = question;
    byId("explanation").textContent = explanation;
    if (lesson.error && (stage > 1 || !tree)) {
        view.append(element("p", lesson.expectedError ? "这一阶段没有结果。先读上方的诊断，再点「恢复原例」比较。" :
            "编译在这里之前停止了。根据上方诊断修改源码，再生成一次报告。", "content hint"));
        return;
    }
    [normalization, syntaxTree, semantics, irView, replay, nativeView][stage]();
}
function normalization() {
    const body = element("div", undefined, "content");
    const expanded = lesson.normalized.filter(row => row.entry && row.line === selectedLine);
    const before = element("div", undefined, "transform");
    before.append(element("span", "原始源码", "sub"), element("pre", lines[selectedLine - 1] ?? ""));
    const after = element("div", undefined, "transform after");
    after.append(element("span", "交给解析器", "sub"),
        element("pre", expanded.map(row => row.text).join("") || "这一行没有保留下来的字符"));
    body.append(before, element("div", "↓", "down"), after);
    const words = element("div", undefined, "tokens");
    tree.nodes.forEach((node, id) => {
        if (nodeLine(node) !== selectedLine || node.groups.some(group => group.length) || !snippet(id).trim()) return;
        const item = button(undefined, () => {
            selectedNode = id;
            compact = false;
            folded.clear();
            go(1);
        }, "token");
        item.append(element("strong", snippet(id)), element("small", node.name, "mono"));
        words.append(item);
    });
    if (words.childElementCount) body.append(element("h3", "解析器识别出的末端节点"), words);
    const full = element("details");
    full.append(element("summary", "展开完整的规范化文本"), element("pre", tree.units[0].text, "rule"));
    body.append(full);
    view.append(body);
    info.append(element("p", "每一行按预处理器保留的来源位置分组。宏展开后，原来的列号可能无法还原。", "hint"));
}
function branchRoot() {
    const ids = new Set();
    tree.nodes.forEach((node, id) => {
        if (nodeLine(node) !== selectedLine || (node.name !== "SENTENCE" && node.parent !== null)) return;
        let parent = node.parent;
        while (parent !== null) {
            if (ids.has(parent)) return;
            parent = tree.nodes[parent].parent;
        }
        ids.add(id);
    });
    if (ids.size) return [...ids];
    let id = tree.nodes.findIndex(node => nodeLine(node) === selectedLine);
    if (id < 0) return [];
    while (tree.nodes[id].parent !== null && tree.nodes[id].name !== "SENTENCE") id = tree.nodes[id].parent;
    return [id];
}
function visibleChildren(ids) {
    const result = [];
    for (let id of ids) {
        let node = tree.nodes[id];
        while (compact && wrappers.has(node.name) && node.groups.flat().length === 1) {
            id = node.groups.flat()[0];
            node = tree.nodes[id];
        }
        if (!compact || node.name !== "EMPTY") result.push(id);
    }
    return result;
}
function inspectNode(id) {
    const node = tree.nodes[id];
    const match = tree.matches[node.match];
    const line = nodeLine(node);
    if (line) {
        markSource(line);
        pc = anchors.get(line)?.[0] ?? null;
    }
    selectedNode = id;
    const old = view.querySelector('.tree-node[aria-pressed="true"]');
    if (old) old.setAttribute("aria-pressed", "false");
    byId("tree-" + id)?.setAttribute("aria-pressed", "true");
    const heading = element("div", undefined, "row");
    const name = node.name + "  ·  " + (snippet(id) || "隐式节点");
    heading.append(element("strong", name, "mono"));
    heading.append(button("在文件中查看", openTreeFile, "mini"));
    if (pc !== null && nodeLine(node)) heading.append(button("看对应 IR →", () => go(3), "mini"));
    const place = node.start ? tree.files[node.start[0]] + " 第 " + node.start[1] + " 行" : "解析器补入";
    info.replaceChildren(heading, element("p", explainTreeNode(tree, id, snippet), "tree-reading"),
        element("p", place + "  ·  " + matchOrigin(match) + "  ·  直接子节点 " + node.groups.flat().length + " 个", "sub"),
        element("pre", match?.rule || node.normalizedRule || "未记录匹配规则", "rule"));
}
function syntaxTree() {
    const diagram = element("div", undefined, "diagram");
    const forest = element("div", undefined, "forest");
    diagram.append(forest);
    view.append(diagram);
    option("精简", () => { compact = true; draw(); }, compact);
    option("完整", () => { compact = false; draw(); }, !compact);
    option(wholeTree ? "当前行" : "全文", () => { wholeTree = !wholeTree; draw(); });
    option("全部展开", () => { folded.clear(); draw(); });
    const roots = visibleChildren(wholeTree ? tree.units[0].roots : branchRoot());
    if (!roots.length) {
        forest.append(element("p", "这一行没有语法节点。试试点击其他源码行。", "hint"));
        return;
    }
    const pending = roots.map(id => ({ id, parent: forest })).reverse();
    while (pending.length) {
        const { id, parent } = pending.pop();
        const node = tree.nodes[id];
        const children = visibleChildren(node.groups.flat());
        const branch = element("div", undefined, "branch");
        const box = element("div", undefined, "node-box");
        const card = button(undefined, () => inspectNode(id), "tree-node");
        card.id = "tree-" + id;
        if (nodeLine(node) === selectedLine) card.dataset.currentLine = "true";
        card.dataset.kind = children.length ? (symbols[node.name] ? "operator" : "grammar") : "literal";
        card.append(element("strong", [node.name, symbols[node.name]].filter(Boolean).join("  ")),
            element("small", snippet(id) || "∅"));
        box.append(card);
        branch.append(box);
        parent.append(branch);
        if (!children.length) continue;
        const closed = folded.has(id);
        const toggle = button(closed ? "+" : "−", () => {
            if (closed) folded.delete(id);
            else folded.add(id);
            selectedNode = id;
            draw();
            byId("tree-" + id).nextSibling.focus({ preventScroll: true });
        }, "fold");
        toggle.setAttribute("aria-expanded", String(!closed));
        toggle.setAttribute("aria-label", (closed ? "展开 " : "折叠 ") + node.name);
        box.append(toggle);
        if (closed) continue;
        const container = element("div", undefined, "children");
        branch.append(container);
        for (const child of children.reverse()) pending.push({ id: child, parent: container });
    }
    const first = forest.querySelector(".tree-node[data-current-line]");
    const preferred = forest.querySelector(".tree-node[data-current-line][data-kind=operator]");
    const chosen = byId("tree-" + selectedNode) || preferred || first;
    if (chosen) {
        inspectNode(Number(chosen.id.slice(5)));
        reveal(diagram, chosen);
    } else {
        info.append(element("p", "当前行没有可见的语法节点。请选择其他源码行，或展开折叠的分支。", "hint"));
    }
}
function table(labels, rows) {
    const box = element("div", undefined, "stage-table");
    const grid = element("table");
    const header = grid.createTHead().insertRow();
    for (const label of labels) header.append(element("th", label));
    const body = grid.createTBody();
    for (const cells of rows) {
        const row = body.insertRow();
        for (const cell of cells) {
            const td = row.insertCell();
            td.append(cell);
        }
    }
    box.append(grid);
    return box;
}
function semantics() {
    const body = element("div", undefined, "content");
    const chooseLine = line => button("第 " + line + " 行", () => selectLine(line), "mini" + (line === selectedLine ? " selected" : ""));
    body.append(element("h3", "编译器推导出的类型"));
    if (lesson.types.length) {
        body.append(table(["源码", "变量名", "推导结果"], lesson.types.map(item =>
            [chooseLine(item.line), item.name, element("span", item.kinds.join(" / "), "chip")])));
    } else body.append(element("p", "入口文件没有需要记录的推导声明。", "hint"));
    if (lesson.calls.length) {
        body.append(element("h3", "重载选择"), table(["调用位置", "匹配的声明"], lesson.calls.map(call =>
            [chooseLine(call.line), call.targets.join("、")])));
    }
    body.append(element("h3", "调试符号与内存布局"));
    if (lesson.layout.length) {
        body.append(table(["变量", "类型", "作用域", "槽偏移"], lesson.layout.map(item =>
            [item.name, item.type, item.scope || "全局", "+" + item.slot])));
    } else body.append(element("p", "这里没有可见的变量。", "hint"));
    view.append(body);
    info.append(element("p", "槽号以 Y 虚拟机的 64 位单元为单位。调试符号记录了布局，变量的运行值要在执行后观察。", "hint"));
}

function describe(address, vmStep) {
    const row = lesson.ir[address];
    if (!row) {
        info.replaceChildren(element("p", "这行没有对应的 IR 指令。选择一条指令，查看它的来源和作用。", "hint"));
        return;
    }
    const op = row.code.split(/\s/)[0];
    const heading = element("div", undefined, "row");
    heading.append(element("strong", "PC " + address + "   " + row.code, "mono"));
    const hits = visits.get(address) || [];
    if (stage === 3 && hits.length) {
        heading.append(button("回放这条指令 →", () => go(4, address), "mini"));
    }
    if (stage === 3 && lesson.ir[row.target]) {
        heading.append(button("跳到 PC " + row.target, () => {
            const target = lesson.ir[row.target];
            markSource(target.entry ? target.line : null);
            go(3, row.target);
        }, "mini"));
    }
    if (stage === 4 && hits.length > 1) {
        const i = hits.indexOf(step);
        heading.append(button("第 " + (i + 1) + " / " + hits.length + " 次命中 ↻", () => {
            stop();
            showStep(hits[(i + 1) % hits.length]);
        }, "mini"));
    }
    info.replaceChildren(heading);
    if (opNotes[op]) info.append(element("p", opNotes[op], "hint"));
    const detail = [];
    if (row.file) detail.push(row.file + " 第 " + row.line + " 行");
    if (row.scope) detail.push(row.scope);
    if (row.target !== undefined) detail.push("目标 PC " + row.target);
    if (vmStep) detail.push(vmStep.next === null ? "程序结束" : "下一条 PC " + vmStep.next);
    else if (lesson.vm) detail.push("录制中执行 " + hits.length + " 次");
    info.append(element("p", detail.join("  ·  "), "sub"));
}
function instructionList(mode) {
    const grid = element("div", undefined, "list");
    const inVm = mode === "vm";
    const native = mode === "native";
    const filtered = !allIr && !inVm && lesson.ir.length > 80 && anchors.size;
    if (!inVm && lesson.ir.length > 80 && anchors.size) {
        option(allIr ? "只看入口文件" : "全部指令", () => { allIr = !allIr; draw(); });
    }
    lesson.ir.forEach((row, i) => {
        if (filtered && !row.entry && pc !== i) return;
        const item = button(undefined, () => {
            if (inVm) {
                stop();
                const hits = visits.get(i);
                if (hits) showStep(hits.find(hit => hit > step) ?? hits[0]);
                else info.replaceChildren(element("p", "此次录制没有执行 PC " + i + "。", "hint"));
                return;
            }
            pc = i;
            markSource(row.entry ? row.line : null);
            highlightInstructions(grid);
            describe(i);
        }, native ? "c-row" : "ir-row");
        item.dataset.pc = i;
        if (native) {
            item.append(element("b", "PC " + i + "  ·  " + row.code),
                element("pre", row.c?.join("\n") || "没有单独生成 C 语句"));
        } else {
            const [op, ...args] = row.code.split(/\s+/);
            const code = element("span");
            code.append(element("b", op), " " + args.join(" "));
            item.append(element("span", i, "pc"), code);
            if (!inVm) {
                const location = row.file ? (row.entry ? "第 " + row.line + " 行" : row.file + " · " + row.line) : "—";
                if (lesson.vm) item.append(element("span", "×" + (visits.get(i)?.length ?? 0), "hits"));
                item.append(element("span", location, "loc"));
            }
        }
        grid.append(item);
    });
    return grid;
}
function highlightInstructions(grid) {
    for (const item of grid.children) {
        const i = Number(item.dataset.pc);
        item.classList.toggle("related", onLine(i));
        item.setAttribute("aria-pressed", String(pc === i));
        if (pc === i) reveal(grid, item);
    }
    const canvas = view.querySelector(".jumps");
    if (canvas) drawJumps(canvas, grid);
}
function irView() {
    options.append(element("span", lesson.ir.length + " 条指令", "sub"));
    const list = instructionList("ir");
    view.append(list);
    if (lesson.ir.some(item => item.target !== undefined)) {
        const canvas = element("canvas", undefined, "jumps");
        canvas.setAttribute("aria-hidden", "true");
        list.classList.add("with-jumps");
        view.prepend(canvas);
        list.addEventListener("scroll", () => drawJumps(canvas, list));
        resizeObserver.observe(view);
    }
    highlightInstructions(list);
    describe(pc);
}
const resizeObserver = new ResizeObserver(() => {
    const canvas = view.querySelector(".jumps");
    if (canvas) drawJumps(canvas, view.querySelector(".list"));
});
function drawJumps(canvas, list) {
    const scale = window.devicePixelRatio || 1;
    const width = 50;
    const height = list.clientHeight;
    canvas.width = width * scale;
    canvas.height = height * scale;
    canvas.style.height = height + "px";
    const ctx = canvas.getContext("2d");
    ctx.scale(scale, scale);
    const top = list.getBoundingClientRect().top;
    const position = item => {
        const box = item.getBoundingClientRect();
        return box.top - top + box.height / 2;
    };
    const items = new Map();
    for (const item of list.children) {
        items.set(Number(item.dataset.pc), item);
    }
    let lane = 0;
    for (const [address, item] of items) {
        const target = lesson.ir[address].target;
        if (target === undefined) continue;
        const end = items.get(target);
        if (!end) continue;
        const startY = position(item), endY = position(end);
        const x = 10 + (lane++ % 4) * 8;
        const highlighted = address === pc;
        ctx.lineWidth = highlighted ? 2.5 : 1.5;
        ctx.strokeStyle = highlighted ? "#5841cf" : "#8c9cba";
        ctx.beginPath();
        ctx.moveTo(48, startY);
        ctx.lineTo(x, startY);
        ctx.lineTo(x, endY);
        ctx.lineTo(48, endY);
        ctx.moveTo(42, endY - 4);
        ctx.lineTo(48, endY);
        ctx.lineTo(42, endY + 4);
        ctx.stroke();
    }
}
function nativeView() {
    if (lesson.nativeError) {
        view.append(element("pre", lesson.nativeError, "content"));
        return;
    }
    option("完整 C 源码", () => {
        view.replaceChildren(element("pre", lesson.c, "full-code"));
        options.replaceChildren();
        option("返回指令对照", draw);
        info.replaceChildren(element("p", "生成的 C 源码依赖 Y 原生运行库。用 yc build 构建可执行文件。", "hint"));
    });
    const list = instructionList("native");
    view.append(list);
    highlightInstructions(list);
    describe(pc);
}
function stop() {
    cancelAnimationFrame(timer);
    timer = null;
    playingRounds = false;
    if (byId("play")) byId("play").textContent = "播放";
    if (byId("play-rounds")) byId("play-rounds").textContent = "播放关键步";
}
function play() {
    if (timer) {
        stop();
        return;
    }
    if (step === lesson.vm.steps.length) showStep(0);
    byId("play").textContent = "暂停";
    animatePlayback(current => current + 1, 850);
}
function animatePlayback(next, delay) {
    let previous = performance.now(), elapsed = 0;
    const tick = now => {
        elapsed += now - previous;
        previous = now;
        const count = Math.floor(elapsed * speed / delay);
        if (count) {
            elapsed -= count * delay / speed;
            let target = step;
            for (let n = 0; n < count; n++) target = next(target);
            showStep(target);
        }
        if (timer !== null) timer = requestAnimationFrame(tick);
    };
    timer = requestAnimationFrame(tick);
}
function stepSource() {
    stop();
    const steps = lesson.vm.steps;
    let end = step;
    let line;
    while (end < steps.length) {
        const row = lesson.ir[steps[end].pc];
        if (line !== undefined && (!row.entry || row.line !== line || steps[end].pc !== steps[end - 1].pc + 1)) break;
        if (row.entry) line = row.line;
        end++;
    }
    showStep(end);
}
// These are visits to a real instruction, not a second implementation of the algorithm.
function algorithmBoard() {
    const { algorithm, vm } = lesson;
    if (!algorithm && !vm.steps.some(event => event.arrays)) return null;
    const board = element("section");
    board.id = "algorithm-board";
    board.setAttribute("aria-label", algorithm ? "算法关键步与数据变化" : "数组变化");
    const data = element("div", undefined, "algorithm-data");
    const hits = visits.get(algorithm?.pc) || [];
    const end = vm.steps.length;
    const controls = element("div", undefined, "round-controls");
    const count = element("span", "", "mono");
    const jump = target => { stop(); showStep(target); };
    const next = (current = step) => hits.find(at => at > current) ?? end;
    const previous = button("‹", () => jump(hits.findLast(at => at < step) ?? 0));
    const advance = button("›", () => jump(next()));
    previous.id = "prev-round";
    advance.id = "next-round";
    previous.setAttribute("aria-label", "上一个关键步");
    advance.setAttribute("aria-label", "下一个关键步");
    const play = button("播放关键步", () => {
        if (timer) { stop(); return; }
        if (step >= end || step < hits[0]) showStep(hits[0]);
        play.textContent = "暂停";
        playingRounds = true;
        animatePlayback(next, 1200);
    });
    play.id = "play-rounds";
    const finish = button(vm.paused === undefined ? "看结果" : "回到暂停", () => jump(end));
    finish.id = "last-round";
    if (algorithm) {
        const heading = element("div", undefined, "algorithm-title");
        if (algorithm.custom) {
            heading.append(element("strong", "我的程序"), element("span", "跟踪第 " + lesson.ir[algorithm.pc].line + " 行"));
        } else {
            heading.append(element("strong", curriculum[Number(selector.value)].title),
                element("span", "最坏时间 " + algorithm.time),
                element("span", "额外空间 " + algorithm.space));
        }
        controls.append(previous, count, advance, play, finish);
        board.append(heading, controls);
        controls.hidden = !hits.length;
    }
    board.append(data);
    board.update = (event, before) => {
        const round = hits.filter(at => at <= step).length;
        const complete = step === end && vm.exit !== undefined && vm.exit !== null;
        const atHit = round && step === hits[round - 1];
        if (algorithm) {
            previous.disabled = step === 0;
            advance.disabled = finish.disabled = step === end;
            count.textContent = algorithm.action + " " + round + " / " + hits.length;
        }
        data.replaceChildren();
        if (!event) {
            data.append(element("p", "还没有执行第一条指令。", "sub"));
            return;
        }
        const vars = new Map(event.values.map(([name, , value]) => [name, value]));
        const compare = atHit && round > 1 ? vm.steps[hits[round - 2] - 1] : before;
        for (const [name, values] of Object.entries(event.arrays || {})) {
            const row = element("div", undefined, "array-row");
            row.append(element("strong", name, "mono"));
            const pointers = (algorithm?.pointers[name] || "").split(" ").filter(key => vars.has(key));
            const bars = ["bubble", "insertion"].includes(algorithm?.key) && name === "items" &&
                values.every(value => Number(value) >= 0);
            const scale = Math.max(1, ...values.map(Number));
            const cells = element("div", undefined, "array-cells");
            values.forEach((value, index) => {
                const tag = pointers.filter(key => vars.get(key) === String(index)).join("·");
                const cell = element("div", undefined, "array-cell");
                const old = compare?.arrays?.[name]?.[index];
                if (old !== undefined && old !== value) {
                    cell.classList.add("updated");
                    cell.title = "原值 " + old + " → " + value;
                }
                if (tag) cell.classList.add("pointed");
                if (algorithm?.key === "bfs" && name === "queue" && atHit &&
                    (index < Number(vars.get("head")) || index >= Number(vars.get("tail")))) {
                    cell.classList.add("inactive");
                    cell.title = index < Number(vars.get("head")) ? "已出队" : "尚未入队";
                }
                if (name === "items" && algorithm && (
                        vars.has("low") && index >= Number(vars.get("low")) && index <= Number(vars.get("high")) ||
                        vars.has("left") && index >= Number(vars.get("left")) && index <= Number(vars.get("right")))) {
                    cell.classList.add("in-range");
                }
                cell.append(element("small", "[" + index + "]"));
                if (bars) {
                    const bar = element("div", undefined, "array-bar");
                    bar.style.height = 4 + 29 * Math.max(0, Number(value)) / scale + "px";
                    cell.append(bar);
                }
                cell.append(element("b", value));
                if (pointers.length) cell.append(element("small", tag || "\u00a0"));
                cells.append(cell);
            });
            row.append(cells);
            data.append(row);
        }
        if (!algorithm) return;
        const readout = element("div", undefined, "round-values");
        for (const key of algorithm.watch.split(" ")) {
            if (vars.has(key)) readout.append(element("span", key + " = " + vars.get(key), "mono"));
        }
        if (atHit && !algorithm.custom && algorithm.key === "gcd") {
            readout.append(element("strong", vars.get("a") + " % " + vars.get("b") + " = " + event.registers.EAX));
        }
        if (atHit && !algorithm.custom && algorithm.key === "stairs") {
            const i = Number(vars.get("i")), ways = event.arrays.ways;
            readout.append(element("strong", ways[i - 1] + " + " + ways[i - 2] + " = " + ways[i]));
        }
        if (complete) readout.append(element("strong", "输出 " + vm.output));
        if (readout.childElementCount) data.append(readout);
        if (atHit && algorithm.key === "bfs" && event.arrays?.dist && event.arrays?.queue) {
            const layers = new Map();
            event.arrays.dist.forEach((distance, vertex) => {
                if (distance === "-1") return;
                if (!layers.has(distance)) layers.set(distance, []);
                layers.get(distance).push(vertex);
            });
            const levels = element("div", undefined, "bfs-layers");
            for (const distance of [...layers.keys()].sort((a, b) => a - b)) {
                const level = element("div");
                level.append(element("small", "第 " + distance + " 层"));
                for (const v of layers.get(distance)) {
                    level.append(element("b", v, String(v) === vars.get("u") ? "current" : ""));
                }
                levels.append(level);
            }
            data.append(levels);
        }
        if (atHit && (algorithm.key === "gcd" || algorithm.key === "power")) {
            const trail = element("div", undefined, "call-trail");
            hits.slice(Math.max(0, round - 8), round).forEach(at => {
                const frame = vm.steps[at - 1];
                const label = frame.values.filter(([name]) => algorithm.watch.split(" ").includes(name))
                    .map(([name, , value]) => name + "=" + value).join("  ");
                const item = button(label, () => jump(at), "mini mono");
                if (at === step) item.setAttribute("aria-current", "step");
                trail.append(item);
            });
            data.append(trail);
        }
    };
    return board;
}

function replay() {
    if (!lesson.vm) {
        const body = element("div", undefined, "content");
        if (liveLab) body.append(element("p", "编译完成。点「运行 VM」查看输出，或点「调试」从第一条源码语句开始。", "hint"));
        else body.append(element("p", "这份报告只编译了源码。要录制运行过程，请在源码目录执行以下命令，再打开新生成的 HTML。", "hint"),
            element("pre", 'yc learn "' + lesson.file + '" --run', "rule"));
        view.append(body);
        return;
    }
    const paused = lesson.vm.paused !== undefined;
    if (!lesson.vm.steps.length && !paused) {
        view.append(element("p", "没有可回放的指令。", "content hint"));
        return;
    }
    const body = element("div", undefined, "content");
    const controls = element("div", undefined, "transport");
    const start = button("播放", play, "primary");
    start.id = "play";
    start.disabled = !lesson.vm.steps.length;
    if (paused) {
        const resume = button("继续", () => liveLab.resume("continue"));
        resume.id = "resume";
        resume.title = "从真实暂停位置继续运行";
        controls.append(resume);
    }
    const slider = element("input");
    slider.type = "range";
    slider.id = "progress";
    slider.min = 0;
    slider.max = lesson.vm.steps.length;
    slider.setAttribute("aria-label", "回放到第几步");
    slider.oninput = () => { stop(); showStep(Number(slider.value)); };
    const count = element("output");
    count.id = "count";
    const speedControl = element("select");
    speedControl.setAttribute("aria-label", "回放倍速");
    for (const rate of [0.5, 1, 2, 4, 10, 25, 50, 100]) speedControl.add(new Option(rate + "×", rate, false, rate === speed));
    speedControl.onchange = () => {
        speed = Number(speedControl.value);
        if (!timer) return;
        const control = byId(playingRounds ? "play-rounds" : "play");
        stop();
        control.click();
    };
    const back = button("上一步", () => { stop(); showStep(step - 1); });
    back.id = "back";
    const atPause = () => paused && step === lesson.vm.steps.length;
    const advance = button("下一步", () => {
        stop();
        if (atPause()) liveLab.resume("step");
        else showStep(step + 1);
    });
    advance.id = "advance";
    const byLine = button("走一行", () => atPause() ? liveLab.resume("line") : stepSource());
    byLine.id = "by-line";
    byLine.title = "跳过非入口代码，走到下一组同一行连续指令的末尾";
    controls.append(start, back, advance, byLine, slider, count, speedControl);
    const grid = element("div", undefined, "vm-grid");
    const state = element("div");
    state.id = "state";
    const list = instructionList("vm");
    list.id = "trace";
    grid.append(list, state);
    const history = element("div");
    history.id = "history";
    const board = algorithmBoard();
    if (board) body.append(board);
    body.append(controls);
    if (curriculum[Number(selector.value)] && !lesson.algorithm) {
        const calls = element("div", undefined, "call-trail");
        calls.append(element("span", "调用顺序", "sub"));
        lesson.vm.steps.forEach((event, i) => {
            if (!lesson.ir[event.pc].code.startsWith("CALL ")) return;
            const first = event.values[0];
            const value = first ? " · " + first[0] + "=" + first[2] : "";
            const frame = button(event.frame + value, () => { stop(); showStep(i + 1); }, "mini mono");
            frame.dataset.step = i + 1;
            frame.title = "回到第 " + (i + 1) + " 步，查看本次调用的栈帧和参数";
            calls.append(frame);
        });
        if (calls.childElementCount > 2) body.append(calls);
    }
    body.append(grid, history);
    view.append(body);
    showStep(step);
}
const memoryCache = new WeakMap();
function memoryAt(events, index) {
    if (index < 0 || !events[index]) return {base: 0, memory: []};
    const event = events[index];
    if (!event.cells) return {base: event.base, memory: event.memory.slice(-1000)};
    const cached = memoryCache.get(events);
    if (cached?.index === index) return cached.view;
    if (cached?.previous?.index === index) return cached.previous.view;
    const start = cached && cached.index < index ? cached.index + 1 : index - index % 256;
    const cells = cached && cached.index < index ? new Map(cached.cells) : new Map();
    for (let at = start; at <= index; at++) {
        const change = events[at].cells;
        if (change.reset) cells.clear();
        for (const [address, value] of change.changes) cells.set(address, value);
    }
    const {base, size} = event.cells;
    for (const address of cells.keys()) if (address < base || address >= base + size) cells.delete(address);
    const view = {base, memory: Array.from({length: Math.min(size, 1000)}, (_, i) => cells.get(base + i) ?? "0")};
    memoryCache.set(events, {index, cells, view, previous: cached && {index: cached.index, view: cached.view}});
    return view;
}
function framesAt(vm, event) {
    return (event?.frames || []).map(index => vm.frameStates?.[index]).filter(Boolean);
}
function frameExplorer(vm, event) {
    const frames = framesAt(vm, event);
    const panel = element("section", undefined, "frame-explorer");
    panel.setAttribute("aria-label", "按栈帧查看内存");
    panel.append(element("h3", "调用栈与内存分块"));
    if (!frames.length) {
        panel.append(element("p", event ? "这份旧记录没有栈帧信息，请重新录制。" : "执行后显示实际调用栈。", "hint"));
        return {panel, frame: null};
    }
    if (focusedFrame !== "all" && !frames.some(frame => frame.id === focusedFrame)) focusedFrame = null;
    const selected = focusedFrame === "all" ? null : frames.find(frame => frame.id === focusedFrame) || frames[0];
    const all = button("整个栈", () => { stop(); focusedFrame = "all"; focusedSlot = null; showStep(step); }, "mini");
    all.id = "all-frames";
    all.setAttribute("aria-pressed", String(focusedFrame === "all"));
    panel.append(all);
    const blocks = element("div", undefined, "stack-frames");
    blocks.setAttribute("role", "group");
    blocks.setAttribute("aria-label", "选择调用栈帧");
    for (const frame of [...frames].reverse()) {
        const item = button(undefined, () => { stop(); focusedFrame = frame.id; focusedSlot = null; showStep(step); }, "stack-frame");
        item.dataset.frameId = frame.id;
        item.setAttribute("aria-pressed", String(selected?.id === frame.id));
        item.append(element("strong", frame.name + " · #" + frame.id + (frame === frames[0] ? " · 当前" : "")),
            element("span", "[" + frame.base + ", " + frame.end + ") · " + Math.max(0, frame.end - frame.base) + " 个单元", "mono"));
        blocks.append(item);
    }
    panel.append(blocks, element("p", "地址从低到高排列，区间右端不包含在内。点分块查看该次调用的变量。", "hint"));
    if (event.framesTruncated) panel.append(element("p", "调用过深，只展示最近 64 层栈帧。", "hint"));
    return {panel, frame: selected};
}
function frameVariableView(vm, event, previous, frame, container) {
    const oldFrame = framesAt(vm, previous).find(old => old.id === frame.id);
    const render = (variable, oldVariables = oldFrame?.variables || []) => {
        const old = oldVariables.find(item => item.name === variable.name);
        const row = element("div", undefined, "frame-variable");
        const changed = old && old.value !== variable.value;
        const focus = button(variable.name + " = " + variable.value, () => {
            stop();
            focusedSlot = variable.slot;
            const owner = framesAt(vm, event).find(item => variable.slot >= item.base && variable.slot < item.end);
            if (owner && owner.id !== frame.id) focusedFrame = owner.id;
            if (!variable.children && variable.slot !== undefined) {
                watched = {name: variable.name, slot: variable.slot, frame: frame.name, activation: frame.id};
                byId("history").replaceChildren();
            }
            showStep(step);
            byId("state").querySelector('[data-address="' + variable.slot + '"]')?.scrollIntoView({block: "nearest"});
        }, "mini mono" + (changed ? " changed" : ""));
        row.append(focus, element("small", variable.type + (variable.slot === undefined ? "" : " · [" + variable.slot + "]"), "sub"));
        if (variable.storage !== undefined && variable.slot !== undefined && variable.storage !== variable.slot) {
            row.append(element("small", "引用槽 [" + variable.storage + "] → [" + variable.slot + "]", "sub"));
        }
        if (variable.children?.length) {
            const details = element("details");
            const key = frame.id + ":" + variable.name;
            details.open = expandedFrameVariables.has(key);
            details.ontoggle = () => {
                if (details.isConnected) {
                    if (details.open) expandedFrameVariables.add(key);
                    else expandedFrameVariables.delete(key);
                }
            };
            details.append(element("summary", "展开元素 / 字段 · " + variable.children.length + " 项"));
            variable.children.forEach(child => details.append(render(child, old?.children || [])));
            row.append(details);
        }
        if (variable.more) row.append(element("small", "还有 " + variable.more + " 项未展开；录制只保存有限预览。", "hint"));
        return row;
    };
    frame.variables.forEach(variable => container.append(render(variable)));
    if (!frame.variables.length) container.append(element("p", "该帧当前没有可展示的变量。", "hint"));
    if (frame.more) container.append(element("p", "还有 " + frame.more + " 个变量未预览。", "hint"));
}
function showStep(index) {
    const vm = lesson.vm;
    step = Math.max(0, Math.min(index, vm.steps.length));
    const event = vm.steps[step - 1];
    const before = vm.steps[step - 2];
    if (step === vm.steps.length) stop();
    byId("progress").value = step;
    byId("count").textContent = step + " / " + vm.steps.length;
    view.querySelectorAll(".call-trail button").forEach(item => {
        if (Number(item.dataset.step) === step) item.setAttribute("aria-current", "step");
        else item.removeAttribute("aria-current");
    });
    byId("back").disabled = !step;
    const pending = step === vm.steps.length && vm.paused !== undefined;
    byId("algorithm-board")?.update(event, before);
    if (vm.paused !== undefined) {
        byId("view-title").textContent = pending ? "VM 调试 · 已暂停" : "VM 调试 · 回看记录";
        byId("explanation").textContent = pending
            ? "高亮的是即将执行的指令。下一步执行这条指令，走一行前进到入口文件的下一条语句。继续运行到下一个断点或程序结束。"
            : "你正在查看过去的状态。下一步沿记录前进，继续会从真正的暂停位置恢复执行。";
    }
    byId("advance").disabled = byId("by-line").disabled = step === vm.steps.length && !pending;
    pc = pending ? vm.paused : event?.pc ?? vm.steps[0].pc;
    const row = lesson.ir[pc];
    markSource(row.entry ? row.line : null);
    highlightInstructions(byId("trace"));
    const state = byId("state");
    const explorer = frameExplorer(vm, event);
    state.replaceChildren(explorer.panel, element("h3", explorer.frame ? explorer.frame.name + " · 调用 #" + explorer.frame.id : "当前栈帧 · " + (event?.frame || "全局")));
    const variables = element("div", undefined, "values");
    if (explorer.frame) frameVariableView(vm, event, before, explorer.frame, variables);
    for (const [name, slot, value] of explorer.frame ? [] : event?.values || []) {
        const previous = before?.values.find(item => item[0] === name && item[1] === slot);
        const changed = !previous || previous[2] !== value;
        const chip = button(name + " = " + value + "  [" + slot + "]", () => {
            stop();
            watched = { name, slot, frame: event.frame };
            showHistory();
        }, "kbd mono" + (changed ? " changed" : ""));
        chip.title = "查看 " + name + " 在这个槽的值变化";
        variables.append(chip);
    }
    if (!variables.childElementCount) variables.append(element("span", "当前帧暂无可展示的标量", "sub"));
    const registers = element("div", undefined, "registers");
    const notes = { EAX: "累加器和返回值", EBX: "辅助寄存器", EIP: "指令指针", EFG: "条件标志", EBP: "当前帧基址", ESP: "栈顶", ETP: "待调用帧的基址" };
    for (const [name, note] of Object.entries(notes)) {
        const value = event?.registers[name] ?? "0";
        const changed = value !== (before?.registers[name] ?? "0");
        const reg = element("div", name, "reg" + (changed ? " changed" : ""));
        reg.title = name + " · " + note;
        reg.append(element("strong", value));
        registers.append(reg);
    }
    state.append(variables, element("h3", "寄存器 · 当前执行状态"), registers);
    const memory = element("div", undefined, "memory");
    const previousMemory = memoryAt(vm.steps, step - 2);
    const currentMemory = memoryAt(vm.steps, step - 1);
    const frame = explorer.frame;
    if (frame?.base >= 7) {
        const header = element("details", undefined, "frame-header");
        header.append(element("summary", "调用信息 · [" + (frame.base - 7) + ", " + frame.base + ")"));
        ["调用者栈顶", "调用者帧基址", "保存 EAX", "保存 EBX", "保存 EFG", "保存 ETP", "返回指令地址"].forEach((label, i) => {
            const address = frame.base - 7 + i;
            header.append(element("div", label + " [" + address + "] = " + (currentMemory.memory[address - currentMemory.base] ?? "未在内存窗口中录制"), "mono"));
        });
        state.append(header);
    }
    currentMemory.memory.forEach((value, i) => {
        const address = currentMemory.base + i;
        if (frame && (address < frame.base || address >= frame.end)) return;
        const changed = value !== previousMemory.memory[address - previousMemory.base];
        const slot = element("div", "[" + address + "]", "slot" + (changed ? " changed" : "") + (focusedSlot === address ? " selected-slot" : ""));
        slot.dataset.address = address;
        slot.append(element("strong", value));
        memory.append(slot);
    });
    if (memory.childElementCount) state.append(element("h3", (frame ? frame.name + " 的内存" : "栈内存") + " · " + memory.childElementCount + " 个单元（最多 1000 个）"), memory);
    if (frame && frame.end > frame.base && (frame.base < currentMemory.base || frame.end > currentMemory.base + currentMemory.memory.length)) {
        state.append(element("p", "该帧部分内存超出已录制的栈顶 1000 单元窗口。变量使用单独的类型化预览；缺失单元不显示为零。", "hint"));
    }
    const output = Array.from(vm.output).slice(0, event?.written || 0).join("");
    state.append(element("h3", "程序输出"), element("pre", output || "▏", "console"));
    showHistory();
    if (pending) {
        const location = row.entry ? "第 " + row.line + " 行" : row.file || "编译器生成";
        info.replaceChildren(element("strong", "暂停在 " + location + " · 即将执行 PC " + pc + "  " + row.code, "mono"),
            element("p", "当前高亮的是尚未执行的指令。点「下一步」执行它，或「继续」运行到下一个断点。", "hint"));
        return;
    }
    if (event) describe(pc, event);
    else info.replaceChildren(element("p", "准备执行 PC " + pc + "。点「下一步」执行第一条指令。", "hint"));
    if (step === vm.steps.length) {
        const status = vm.error || vm.stopped || "执行结束，退出码 " + vm.exit;
        info.append(element("p", status, "hint"));
    }
}

let watched;
function showHistory() {
    const box = byId("history");
    if (!watched) {
        box.replaceChildren();
        return;
    }
    if (!box.hasChildNodes()) {
        const { name, slot, frame } = watched;
        const changes = element("div", undefined, "changes");
        const close = button("收起", () => { watched = null; showHistory(); }, "mini");
        const title = element("div", undefined, "row");
        title.append(element("h3", (frame || "全局") + " · " + name + " [" + slot + "] 的值变化"), close);
        box.replaceChildren(title, changes);
        let last;
        watched.active = null;
        watched.changes = [];
        lesson.vm.steps.forEach((snapshot, i) => {
            let value;
            if (watched.activation !== undefined) {
                const owner = framesAt(lesson.vm, snapshot).find(item => item.id === watched.activation);
                if (!owner) return;
                const find = variables => {
                    for (const variable of variables) {
                        if (variable.name === name && variable.slot === slot) return variable.value;
                        const child = find(variable.children || []);
                        if (child !== undefined) return child;
                    }
                };
                value = find(owner.variables);
            } else {
                if (snapshot.frame !== frame) return;
                value = snapshot.values.find(v => v[0] === name && v[1] === slot)?.[2];
            }
            if (value !== undefined && value !== last) {
                const item = button(undefined, () => { stop(); showStep(i + 1); }, "mini mono");
                item.append(element("small", "第 " + (i + 1) + " 步"), element("strong", value));
                changes.append(item);
                watched.changes.push({ at: i + 1, item });
            }
            last = value;
        });
    }
    const current = watched.changes.findLast(change => change.at <= step);
    if (current !== watched.active) {
        watched.active?.item.removeAttribute("aria-current");
        watched.active = current;
        if (current) {
            current.item.setAttribute("aria-current", "step");
            reveal(current.item.parentNode, current.item);
        }
    }
}

stages.forEach(([label], i) => {
    if (i) byId("stages").append(element("span", i === 5 ? "/" : "→", "arrow"));
    const tab = button(undefined, () => go(i), "stage");
    tab.append(element("span", i < 4 ? i + 1 : i === 4 ? "5a" : "5b"), label);
    byId("stages").append(tab);
});
byId("prev").onclick = () => go(stage - 1);
byId("next").onclick = () => go((stage + 1) % stages.length);
const selector = byId("lesson");
const curriculum = lessons.filter(item => item.key);
const algorithms = curriculum.filter(item => item.algorithm);
byId("open-algorithms").hidden = !algorithms.length;
const catalog = byId("catalog");
const search = byId("course-search");
const groups = new Map();
lessons.forEach((item, i) => {
    if (item.topic && !groups.has(item.topic)) {
        const group = element("optgroup");
        group.label = item.topic;
        groups.set(item.topic, group);
        selector.append(group);
    }
    (groups.get(item.topic) || selector).append(new Option(item.title, i));
});
const number = n => String(n + 1).padStart(2, "0");
function showCourse(index, original, variant) {
    byId("course").hidden = !original.key;
    if (!original.key) return;
    byId("chapter").textContent = original.algorithm?.group || original.topic;
    byId("objective").textContent = original.hint;
    byId("ordinal").textContent = number(index) + " / " + curriculum.length;
    byId("prev-lesson").disabled = index === 0;
    byId("next-lesson").disabled = index === curriculum.length - 1;
    byId("observe").textContent = original.algorithm ? "看算法步骤 →" : "看" + stages[original.stage][0] + " →";
    byId("observe").onclick = () => {
        if (original.stage === 4 && lesson.vm) {
            step = visits.get(original.algorithm?.pc)?.[0] ?? lesson.vm.steps.length;
        }
        go(original.stage);
    };
    const challenge = byId("challenge");
    challenge.append(element("strong", "想一想"), element("p", original.question));
    if (original.stdin) challenge.append(element("p", "本课预置输入为 " + original.stdin, "sub"));
    const details = element("details");
    details.append(element("summary", "查看答案与解释"), element("p", original.answer));
    if (lesson.vm && !lesson.vm.error && !lesson.vm.stopped && lesson.vm.paused === undefined) {
        const field = element("input");
        field.placeholder = "预测输出";
        field.setAttribute("aria-label", "预测当前程序的输出");
        const feedback = element("span", "", "sub");
        feedback.setAttribute("role", "status");
        const check = () => {
            const value = field.value.trim();
            feedback.textContent = !value ? "请先填写答案" : value === lesson.vm.output.trim() ?
                "答对了！" : "再试试，或展开解释";
        };
        field.onkeydown = event => { if (!event.isComposing && event.key === "Enter") check(); };
        const row = element("div", undefined, "prediction");
        row.append(field, button("核对", check, "mini"), feedback);
        challenge.append(row);
        details.append(element("p", "当前程序输出 " + lesson.vm.output, "mono"));
    }
    challenge.append(details);
    if (/^https?:$/.test(location.protocol) && !new URLSearchParams(location.search).has("write")) {
        const hash = "#" + original.key + (variant ? "/compare" : "");
        if ((index || variant || location.hash) && location.hash !== hash) history.replaceState(null, "", hash);
    }
}
function filterCatalog() {
    const container = byId("catalog-results");
    container.replaceChildren();
    const query = search.value.trim().toLowerCase();
    const sections = new Map();
    curriculum.forEach((item, i) => {
        const focused = catalog.classList.contains("algorithms");
        if (focused && !item.algorithm) return;
        const group = focused ? item.algorithm.group : item.topic;
        const fields = [item.topic, item.title, item.key, item.hint, item.question, item.source, number(i),
            item.algorithm?.group || "", item.algorithm?.time || ""];
        if (!fields.some(field => field.toLowerCase().includes(query))) return;
        if (!sections.has(group)) {
            const section = element("section");
            section.append(element("h3", group));
            sections.set(group, section);
            container.append(section);
        }
        const entry = button(undefined, () => {
            catalog.close();
            choose(i);
        }, "catalog-entry");
        entry.append(element("span", number(i)), element("strong", item.title));
        if (focused) entry.append(element("small", item.algorithm.time, "mono"));
        entry.title = item.hint;
        if (Number(selector.value) === i) entry.setAttribute("aria-current", "page");
        sections.get(group).append(entry);
    });
    if (!sections.size) container.append(element("p", "没有匹配的课程。可以试试「递归」或「数组」。", "hint"));
    container.scrollTop = 0;
}
function openCatalog(focused) {
    stop();
    search.value = "";
    catalog.classList.toggle("algorithms", focused);
    byId("catalog-title").textContent = focused ? "算法专题 · " + algorithms.length + " 课" : "课程目录 · " + curriculum.length + " 课";
    filterCatalog();
    catalog.showModal();
    if (focused && /^https?:$/.test(location.protocol)) {
        const previous = location.hash || location.pathname + location.search;
        history.replaceState(null, "", "#algorithms");
        catalog.addEventListener("close", () => {
            if (location.hash === "#algorithms") history.replaceState(null, "", previous);
        }, { once: true });
    }
    search.focus();
}
byId("open-catalog").onclick = () => openCatalog(false);
byId("open-algorithms").onclick = () => openCatalog(true);
search.oninput = filterCatalog;
byId("close-catalog").onclick = () => catalog.close();
byId("prev-lesson").onclick = () => choose(Number(selector.value) - 1);
byId("next-lesson").onclick = () => choose(Number(selector.value) + 1);
selector.onchange = () => choose(Number(selector.value));
byId("chooser").hidden = lessons.length < 2;
function downloadText(name, text, type) {
    const url = URL.createObjectURL(new Blob([text], { type: type + ";charset=utf-8" }));
    const link = element("a");
    link.download = name;
    link.href = url;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
}
byId("save").onclick = () => downloadText(liveLab?.editing() ? "main.y" : lesson.file,
    liveLab?.source() ?? lesson.source, "text/plain");

const treeViewer = byId("tree-viewer");
const treePreview = byId("tree-preview");
function openTreeFile() {
    if (!tree) return;
    stop();
    const focus = selectedNode ?? tree.nodes.findIndex(node => nodeLine(node) === selectedLine && node.name !== "SENTENCE");
    const data = { ...tree, sourceName: lesson.file, parsed: lesson.parsed, diagnostic: lesson.error ?? null,
        focus: focus < 0 ? null : focus };
    const json = JSON.stringify(data).replace(/[<>&\u2028\u2029]/g,
        ch => "\\u" + ch.charCodeAt(0).toString(16).padStart(4, "0"));
    const name = lesson.file.replace(/\.y$/i, "") + ".parse.html";
    byId("tree-filename").textContent = name;
    // The preview and the saved report use exactly the same bytes.
    treePreview.srcdoc = treeTemplate.replace("__Y_TREE_DATA__", () => json);
    treeViewer.showModal();
    const original = curriculum[Number(selector.value)];
    if (original && /^https?:$/.test(location.protocol) && !new URLSearchParams(location.search).has("write")) {
        const suffix = lesson.source === original.variant.source ? "/compare" : "";
        history.replaceState(null, "", "#" + original.key + suffix + "/tree");
    }
}
byId("open-tree").onclick = openTreeFile;
byId("close-tree").onclick = () => treeViewer.close();
treeViewer.onclose = () => {
    if (treeViewer.open) return;
    treePreview.removeAttribute("srcdoc");
    if (location.hash.endsWith("/tree") && /^https?:$/.test(location.protocol)) {
        history.replaceState(null, "", location.hash.slice(0, -5));
    }
};
byId("download-tree").onclick = () => downloadText(byId("tree-filename").textContent, treePreview.srcdoc, "text/html");
function openLessonLink() {
    const [key, ...modes] = location.hash.slice(1).split("/");
    if (key === "algorithms" && algorithms.length && !new URLSearchParams(location.search).has("write")) {
        choose(curriculum.indexOf(algorithms[0]));
        openCatalog(true);
        return true;
    }
    const index = curriculum.findIndex(item => item.key === key);
    if (index < 0) return false;
    choose(index, modes.includes("compare"));
    if (modes.includes("tree") && !new URLSearchParams(location.search).has("write")) openTreeFile();
    return true;
}
if (!openLessonLink()) choose(0);
window.addEventListener("hashchange", () => {
    if (catalog.open) catalog.close();
    if (treeViewer.open) treeViewer.close();
    if (!selector.disabled && !byId("chooser").hidden) openLessonLink();
});
