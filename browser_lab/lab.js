// Local HTML reports remain usable without a server or a Worker.
if (location.protocol === "http:" || location.protocol === "https:") enableLab();

function enableLab() {
    const workerURL = "lab/worker.mjs?v=__LAB_VERSION__";
    const source = document.querySelector(".source");
    const toolbar = element("div", undefined, "lab-bar");
    const edit = button("编辑源码", () => {
        toggleEditor(editor.hidden);
        if (editor.hidden) {
            byId("diagnostic").hidden = !byId("diagnostic").textContent;
            if (Number(selector.value) === draftIndex) finishMessage();
            else say(loaded ? "编译器已就绪。" : ready);
        }
    });
    edit.id = "edit-source";
    const compile = button("编译", () => send("compile"));
    compile.id = "compile";
    const run = button("▶ 运行 VM", () => send("run"), "primary");
    run.id = "run";
    run.title = "编译并运行当前程序 (Ctrl + Enter)";
    const debug = button("调试", () => send("debug"));
    debug.id = "debug";
    debug.title = "从第一条源码语句开始单步调试";
    const cancel = button("停止", () => terminate("已停止，源码仍然保留。"));
    cancel.id = "cancel";
    cancel.hidden = true;
    toolbar.append(edit, compile, run, debug, cancel);
    source.querySelector(".bar").after(toolbar);
    const editor = element("div", undefined, "editor");
    editor.hidden = true;
    const gutter = element("div", undefined, "gutter");
    const input = element("textarea");
    input.id = "program";
    input.spellcheck = false;
    input.wrap = "off";
    input.autocapitalize = "off";
    input.setAttribute("aria-label", "编辑 Y 源码");
    editor.append(gutter, input);
    byId("lines").before(editor);
    const prefs = element("details", undefined, "prefs");
    const consoleInput = element("textarea");
    consoleInput.id = "stdin";
    consoleInput.setAttribute("aria-label", "虚拟机标准输入");
    consoleInput.placeholder = "例如输入一行文字，按回车补上换行符。";
    consoleInput.spellcheck = false;
    const limit = element("select");
    limit.id = "limit";
    for (const n of [200, 1000, 5000, 10000, 50000, 100000]) limit.add(new Option(n + " 步", n, false, n === 100000));
    const limitLabel = element("label", "最多执行 ");
    limitLabel.append(limit);
    prefs.append(element("summary", "标准输入与指令上限"), consoleInput, limitLabel);
    const status = element("div", undefined, "lab-status");
    status.id = "lab-status";
    status.setAttribute("role", "status");
    toolbar.after(status);
    const preview = element("pre", undefined, "lab-preview");
    preview.hidden = true;
    status.after(preview);
    source.querySelector(".source-foot").after(prefs);
    const draftIndex = lessons.length;
    const breaks = new Set();
    const writer = createWriter(input, gutter, () => {
        if (isPaused()) terminate("调试已停止。");
        breaks.clear();
        consoleInput.value = "";
    });
    if (writer) edit.hidden = true;
    let worker, watchdog, loaded, pending;
    function say(text, kind = "") {
        preview.hidden = true;
        status.textContent = text;
        status.dataset.kind = kind;
    }
    const ready = "在本机浏览器编译，首次运行需下载约 14 MB。";
    const foot = source.querySelector(".source-foot span");
    const work = document.querySelector(".work");
    const experiment = byId("experiment");
    const currentText = () => editor.hidden ? lesson.source : input.value;
    const isPaused = () => lesson.vm?.paused !== undefined;
    const dirty = () => !editor.hidden && input.value !== lesson.source;
    const treeButton = byId("open-tree");
    const needsParse = () => writer?.initial || dirty();
    treeButton.onclick = () => needsParse() ? send("tree") : openTreeFile();
    const breakLabel = n => (breaks.has(n) ? "清除" : "设置") + "第 " + n + " 行断点";
    function showBreaks() {
        for (const [i, item] of Array.from(gutter.children).entries()) {
            item.title = breakLabel(i + 1);
            item.setAttribute("aria-pressed", String(breaks.has(i + 1)));
            item.setAttribute("aria-label", item.title);
        }
        byId("lines").querySelectorAll(".ln").forEach((item, i) => {
            item.classList.toggle("break", breaks.has(i + 1));
            item.title = breakLabel(i + 1);
        });
        const marks = Array.from(breaks).sort((a, b) => a - b);
        foot.textContent = marks.length ? "断点在第 " + marks.join("、") + " 行" :
            (editor.hidden ? "点行号设断点，点代码追踪" : "点行号设断点 · Ctrl + Enter 运行");
    }
    function toggleBreak(number) {
        if (pending) return;
        if (breaks.has(number)) breaks.delete(number);
        else breaks.add(number);
        showBreaks();
    }
    byId("lines").addEventListener("click", event => {
        const number = event.target.closest(".ln");
        if (!number) return;
        event.stopPropagation();
        toggleBreak(Number(number.textContent));
    }, true);
    function updateLines() {
        const count = Math.min(1000, input.value.split("\n").length);
        for (const n of breaks) if (n > count) breaks.delete(n);
        while (gutter.childElementCount > count) gutter.lastChild.remove();
        while (gutter.childElementCount < count) {
            const n = gutter.childElementCount + 1;
            gutter.append(button(n, () => toggleBreak(n)));
        }
        gutter.scrollTop = input.scrollTop;
        writer?.paint();
        showBreaks();
    }
    function controls() {
        const busy = !!pending;
        treeButton.disabled = busy || (needsParse() ? !currentText().trim() : !tree);
        treeButton.title = needsParse() ? "只编译当前源码并查看语法树，不运行程序" : "查看或下载本次编译的语法树和解读";
        for (const item of [edit, compile, run, debug, limit, consoleInput, experiment]) item.disabled = busy;
        input.readOnly = busy;
        consoleInput.disabled = limit.disabled = busy || isPaused() && !dirty();
        selector.disabled = busy || dirty();
        selector.title = dirty() ? "请先编译或撤销编辑，再切换示例" : "切换课堂示例";
        cancel.hidden = !busy && !isPaused();
        experiment.hidden = !editor.hidden || !lessons[Number(selector.value)]?.variant;
        const stale = dirty() && !writer?.initial;
        work.classList.toggle("stale", stale);
        work.inert = busy || stale;
        byId("course").inert = busy || dirty();
        byId("stages").inert = byId("prev").inert = byId("next").inert = busy || stale || !!writer?.initial;
        if (writer) writer.busy(busy);
    }
    function toggleEditor(visible, focus = true) {
        stop();
        editor.hidden = !visible;
        byId("lines").hidden = visible;
        byId("filename").textContent = visible ? "main.y" : lesson.file;
        byId("source-position").hidden = visible;
        if (visible) {
            if (!writer) {
                input.value = lesson.source;
                input.scrollTop = 0;
                input.setSelectionRange(0, 0);
            }
            if (focus) input.focus();
            updateLines();
        }
        edit.textContent = visible ? "返回源码" : "编辑源码";
        controls();
        showBreaks();
    }
    input.onscroll = () => {
        gutter.scrollTop = input.scrollTop;
        writer?.syncScroll();
    };
    input.oninput = () => {
        stop();
        writer?.save();
        updateLines();
        controls();
        edit.textContent = dirty() ? "撤销编辑" : "返回源码";
        byId("diagnostic").hidden = dirty() || !byId("diagnostic").textContent;
        if (writer?.initial) say("按 Ctrl + Enter 运行，或点「编译」查看语法树。");
        else say(dirty() ? "源码已修改，编译后更新右侧视图。" : "源码与上次编译一致。");
    };
    input.onkeydown = event => {
        if (event.isComposing || pending || event.keyCode === 229) return;
        if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
            event.preventDefault();
            send("run");
        } else if (writer && event.key === "Enter" && !event.shiftKey) {
            writer.indent(event);
        } else if (event.key === "Tab" && !event.shiftKey) {
            event.preventDefault();
            input.setRangeText("    ", input.selectionStart, input.selectionEnd, "end");
            input.oninput();
        }
    };
    if (writer) {
        input.onclick = () => {
            if (!pending && !writer.initial && !dirty() && input.selectionStart === input.selectionEnd) {
                selectLine(input.value.slice(0, input.selectionStart).split("\n").length);
            }
        };
    }
    function pausedMessage(vm) {
        const row = lesson.ir[vm.paused];
        const place = row.entry ? "第 " + row.line + " 行" : "PC " + vm.paused;
        return (vm.reason === "breakpoint" ? "命中断点" : "已暂停") + " · " + place + " 尚未执行当前指令。";
    }
    function finishMessage() {
        const vm = lesson.vm;
        const problem = lesson.error || vm?.error || vm?.stopped;
        const missing = vm?.missing?.length ? " 第 " + vm.missing.join("、") + " 行没有可执行语句。" : "";
        if (problem) say(problem.split("\n")[0].replace("/home/pyodide/", "") + missing, "error");
        else if (!vm) say("编译通过 · 共 " + lesson.ir.length + " 条 IR 指令。", "success");
        else if (isPaused()) say(pausedMessage(vm) + missing, "busy");
        else say("运行结束 · " + vm.steps.length + " 步 · 退出码 " + vm.exit + missing, "success");
        if (vm?.output) {
            preview.hidden = false;
            preview.textContent = "输出  " + vm.output;
        }
    }
    function invalidate() {
        const vm = isPaused() ? lesson.vm : lessons[draftIndex]?.vm;
        if (vm?.paused !== undefined) {
            delete vm.paused;
            vm.stopped = "调试已结束，保留此前的执行记录。";
        }
    }
    function terminate(text, error = false) {
        clearTimeout(watchdog);
        stop();
        worker?.terminate();
        worker = null;
        loaded = false;
        pending = null;
        invalidate();
        controls();
        say(text, error ? "error" : "");
        if (stage === 4) draw();
    }
    function received({ data }) {
        if (data.status) {
            say(data.status, "busy");
            if (data.ready) {
                loaded = true;
                clearTimeout(watchdog);
                watchdog = setTimeout(() => terminate("运行超过 30 秒，已停止。请缩小示例后重试。", true), 30000);
            }
            return;
        }
        clearTimeout(watchdog);
        if (data.error) {
            terminate("无法完成操作 · " + data.error + "。可重试或切换到课堂示例。", true);
            return;
        }
        const { lesson: result, update } = data.result;
        const previewTree = pending === "tree";
        pending = null;
        if (result) {
            writer?.compiled();
            const index = Number(selector.value);
            const original = curriculum[index];
            if (!writer && original && result.source === lesson.source) {
                choose(index, result.source === original.variant.source, result.vm ? 4 : 1, result);
            } else {
                // A numeric edit or a new input array can change both line numbers and PCs.
                // Only keep guided stepping if the new program still has the same unique landmark.
                if (!writer && lesson.algorithm && !result.error) {
                    const { anchor, opcode } = lesson.algorithm;
                    const matches = result.source.split("\n").flatMap((line, i) => line.includes(anchor) ? [i + 1] : []);
                    const pc = result.ir.findIndex(row => row.entry && row.line === matches[0] && row.code.startsWith(opcode));
                    if (matches.length === 1 && pc >= 0) {
                        result.algorithm = { ...lesson.algorithm, pc, custom: true };
                    }
                }
                if (!lessons[draftIndex]) selector.add(new Option("我的程序", draftIndex));
                lessons[draftIndex] = result;
                if (!writer && location.hash) history.replaceState(null, "", location.pathname + location.search);
                choose(draftIndex, false, result.vm ? 4 : 1);
            }
            if (result.error) {
                toggleEditor(true);
                if (result.focus) {
                    const rows = input.value.split("\n");
                    const start = rows.slice(0, result.focus - 1).reduce((n, s) => n + s.length + 1, 0);
                    input.setSelectionRange(start, start + (rows[result.focus - 1]?.length || 0));
                    input.scrollTop = (result.focus - 3) * 26;
                }
            } else if (writer && !isPaused()) {
                input.focus({ preventScroll: true });
            }
        } else {
            const events = lesson.vm.steps;
            if (events.length !== update.start) return terminate("运行记录不匹配，请重新运行。", true);
            const frames = lesson.vm.frameStates || [];
            if (frames.length !== update.frameStart) return terminate("栈帧记录不匹配，请重新运行。", true);
            update.steps.forEach((event, i) => {
                if (!visits.has(event.pc)) visits.set(event.pc, []);
                visits.get(event.pc).push(events.length + i + 1);
            });
            lesson.vm = { ...update, steps: events.concat(update.steps), frameStates: frames.concat(update.frameStates || []) };
            step = lesson.vm.steps.length;
            const messages = [...lesson.warnings, update.error, update.stopped].filter(Boolean);
            byId("diagnostic").hidden = !messages.length;
            byId("diagnostic").textContent = messages.join("\n");
            go(4);
        }
        controls();
        finishMessage();
        if (previewTree && result?.tree) openTreeFile();
    }
    function send(action) {
        if (pending) return;
        stop();
        const resume = ["step", "line", "continue"].includes(action);
        if (resume && (!worker || !isPaused())) return;
        const message = { action: action === "tree" ? "compile" : action, breaks: Array.from(breaks) };
        if (!resume) {
            message.source = currentText();
            if (!message.source.trim()) return say("请输入 Y 源码。", "error");
            if (message.source.length > 32768 || message.source.split("\n").length > 1000 || consoleInput.value.length > 8192) {
                return say("课堂程序最多 1000 行、32768 个字符，标准输入最多 8192 个字符。", "error");
            }
            message.stdin = consoleInput.value;
            message.limit = Number(limit.value);
            invalidate();
        }
        pending = action;
        controls();
        say(loaded ? "正在处理…" : "正在加载浏览器运行环境，首次约 14 MB…", "busy");
        watchdog = setTimeout(() => terminate("加载超时，请检查网络后重试。", true), 90000);
        try {
            if (!worker) {
                worker = new Worker(workerURL, { type: "module" });
                worker.onmessage = received;
                worker.onerror = () => terminate("加载失败，请检查网络或换用新版浏览器后重试。", true);
            }
            worker.postMessage(message);
        } catch (error) {
            terminate(error.message, true);
        }
    }
    liveLab = {
        source: currentText,
        editing: () => !editor.hidden,
        highlight: writer?.highlight,
        resume: send,
        selected(index, rerun) {
            if (index !== draftIndex && !rerun) {
                breaks.clear();
                consoleInput.value = lessons[index]?.stdin || "";
                prefs.open = !!consoleInput.value;
                say(loaded ? "编译器已就绪。点击编辑源码，试试自己的程序。" : ready);
            } else finishMessage();
            toggleEditor(!!writer, false);
            return index === draftIndex || rerun ? lesson.vm?.steps.length || 0 : 0;
        }
    };
    if (writer) {
        writer.start();
        toggleEditor(true);
        say(ready);
    } else liveLab.selected(Number(selector.value));
}
