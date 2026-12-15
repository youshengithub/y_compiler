// The writing view uses the same compiler, debugger and views as classroom examples.
function createWriter(input, gutter, onReplace) {
    const writing = new URLSearchParams(location.search).get("write") === "1";
    const switchMode = element("a", writing ? "← 课堂示例" : "自己写代码", "switch-mode");
    switchMode.href = writing ? "learn.html" : "learn.html?write=1";
    byId("chooser").before(switchMode);
    byId("save").title = "下载当前 Y 源码";
    if (!writing) return null;

    const storageKey = "y-lab:main.y";
    const indicator = element("span", "", "sub");
    const guide = document.querySelector(".guide");
    const mirror = element("pre", undefined, "highlight-code");
    const pane = element("div", undefined, "writing-pane");
    mirror.setAttribute("aria-hidden", "true");
    input.before(pane);
    pane.append(mirror, input);
    input.placeholder = "从这里开始写 Y 代码…";
    input.autocomplete = "off";
    input.setAttribute("autocorrect", "off");
    input.setAttribute("aria-label", "编写 main.y");
    input.setAttribute("aria-keyshortcuts", "Control+Enter Meta+Enter");
    document.title = "写 Y 代码 · Y 编译实验室";
    document.body.classList.add("writing");
    byId("chooser").hidden = true;
    byId("source-position").after(indicator);
    let initial = true;
    let markedLine;
    let insert;
    let previous;
    let busy = false;
    const picker = element("input");
    picker.type = "file";
    picker.accept = ".y";
    picker.hidden = true;
    const open = button("打开 .y", () => picker.click());
    open.id = "open-source";
    open.title = "将一个本地 Y 文件读入 main.y，不会自动运行";
    const swap = button("换回上一份", () => replaceSource(previous), "mini");
    swap.hidden = true;
    byId("save").before(picker, open);
    gutter.closest(".source").querySelector(".source-foot").append(swap);
    function replaceSource(text) {
        if (busy || input.value === text) return;
        previous = input.value;
        swap.hidden = !previous;
        onReplace();
        input.value = text;
        input.setSelectionRange(0, 0);
        input.scrollTop = input.scrollLeft = 0;
        input.dispatchEvent(new Event("input"));
        input.focus();
    }
    picker.onchange = async () => {
        const file = picker.files[0];
        picker.value = "";
        if (!file) return;
        const warn = message => {
            const status = byId("lab-status");
            status.dataset.kind = "error";
            status.textContent = message;
        };
        if (!/\.y$/i.test(file.name) || file.size > 131072) return warn("请选择不超过 128 KB 的 .y 源文件。");
        const before = input.value;
        try {
            const text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer()).replace(/\r\n?/g, "\n");
            if (busy || input.value !== before) return;
            if (text.length > 32768 || text.split("\n").length > 1000) return warn("源文件超过 1000 行或 32768 个字符。");
            replaceSource(text);
        } catch {
            warn("读取失败，请选择 UTF-8 编码的 Y 源文件。");
        }
    };

    // Only the source is retained for this tab. Input and VM results stay in memory.
    function save() {
        try {
            if (input.value) sessionStorage.setItem(storageKey, input.value);
            else sessionStorage.removeItem(storageKey);
            indicator.textContent = input.value ? "草稿已存于本标签页" : "空白文件";
        } catch {
            indicator.textContent = "未暂存，请下载源码";
        }
        if (initial) insert.disabled = !!input.value.trim();
    }
    function syncScroll() {
        mirror.scrollTop = input.scrollTop;
        mirror.scrollLeft = input.scrollLeft;
    }
    function highlight(line) {
        if (markedLine) markedLine.removeAttribute("aria-current");
        markedLine = gutter.children[line - 1];
        if (markedLine) {
            markedLine.setAttribute("aria-current", "step");
            if (stage === 4 && lesson.vm?.paused !== undefined && step === lesson.vm.steps.length) {
                const top = (line - 1) * 26;
                if (top < input.scrollTop || top + 42 > input.scrollTop + input.clientHeight) {
                    input.scrollTop = Math.max(0, top - input.clientHeight / 2);
                }
            }
        }
    }
    function paint() {
        const fragment = document.createDocumentFragment();
        if (input.value.length <= 32768) {
            for (const line of input.value.split("\n")) fragment.append(codeLine(line), "\n");
        } else fragment.append(input.value);
        mirror.replaceChildren(fragment);
        syncScroll();
        highlight(!initial && input.value === lesson.source ? selectedLine : null);
    }
    function indent(event) {
        const left = input.value.slice(0, input.selectionStart).split("\n").at(-1);
        const indent = left.match(/^[ \t]*/)[0];
        const opens = left.trimEnd().endsWith("{");
        if (!indent && !opens) return;
        event.preventDefault();
        const head = "\n" + indent + (opens ? "    " : "");
        const tail = opens && input.value[input.selectionEnd] === "}" ? "\n" + indent : "";
        const cursor = input.selectionStart + head.length;
        input.setRangeText(head + tail, input.selectionStart, input.selectionEnd, "end");
        input.setSelectionRange(cursor, cursor);
        input.dispatchEvent(new Event("input"));
    }
    function start() {
        lesson = { file: "main.y", source: "" };
        try {
            input.value = sessionStorage.getItem(storageKey) || "";
            indicator.textContent = input.value ? "已恢复本标签页草稿" : "空白文件";
        } catch {
            indicator.textContent = "请下载源码以保存";
        }
        input.setSelectionRange(input.value.length, input.value.length);
        byId("lines").replaceChildren();
        guide.hidden = true;
        document.body.classList.add("before-compile");
        byId("view-title").textContent = "从一段小程序开始";
        byId("stages").querySelector("[aria-current]")?.removeAttribute("aria-current");
        options.replaceChildren();
        view.replaceChildren();
        info.replaceChildren();
        const examples = [
            ["输出", 'println("你好，Y！");', "试着换一句问候语，运行后看看输出。"],
            ["计算", lessons[0].source, "改一改 seed 的值，观察乘法和加法的执行顺序。"],
            ["循环", lessons[1].source, "点第 5 行的行号添加断点，运行时查看每次累加的结果。"],
            ["函数", lessons[2].source, "点「调试」再点「走一行」，看看函数参数和返回值。"]
        ];
        const panel = element("div", undefined, "starter");
        const tabs = element("div", undefined, "row");
        const code = element("pre");
        const hint = element("p", "", "hint");
        const more = element("select");
        more.id = "starter-lessons";
        more.setAttribute("aria-label", "从课程目录选择起始代码");
        more.add(new Option("全部课堂示例", ""));
        for (const group of groups.values()) more.append(group.cloneNode(true));
        let choice, stdin;
        function selectExample(i) {
            const course = more.value ? curriculum[Number(more.value)] : null;
            choice = course ? course.source : examples[i][1];
            stdin = course?.stdin || "";
            tabs.querySelectorAll("button").forEach((tab, j) => tab.setAttribute("aria-pressed", String(i === j)));
            code.replaceChildren();
            for (const line of choice.trimEnd().split("\n")) code.append(codeLine(line), "\n");
            hint.textContent = course ? course.hint : examples[i][2];
        }
        examples.forEach(([label], i) => tabs.append(button(label, () => {
            more.value = "";
            selectExample(i);
        }, "mini")));
        more.onchange = () => selectExample(more.value ? -1 : 0);
        tabs.append(more);
        insert = button("填入空白编辑器", () => {
            if (input.value.trim()) return;
            input.value = choice;
            if (stdin) {
                byId("stdin").value = stdin;
                byId("stdin").closest("details").open = true;
            }
            input.setSelectionRange(choice.length, choice.length);
            input.dispatchEvent(new Event("input"));
            input.focus();
        });
        insert.id = "insert-example";
        insert.disabled = !!input.value.trim();
        selectExample(0);
        panel.append(tabs, code, hint, insert);
        view.append(panel);
        info.append(element("p", "可以从空白文件开始，也可以选一个示例。编译后，这里会显示你的语法树、指令和执行过程。", "hint"));
    }
    return {
        get initial() { return initial; },
        start, save, paint, syncScroll, highlight, indent,
        busy(value) {
            busy = value;
            open.disabled = swap.disabled = value;
            switchMode.hidden = value;
        },
        compiled() {
            initial = false;
            guide.hidden = false;
            document.body.classList.remove("before-compile");
        }
    };
}
