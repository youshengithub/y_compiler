"use strict";

const vscode = acquireVsCodeApi();
const threadSection = document.getElementById("thread-section");
const threadList = document.getElementById("threads");
const threadActions = document.getElementById("thread-actions");
const stack = document.getElementById("stack");
const stackSection = document.getElementById("stack-section");
const source = document.getElementById("source");
const status = document.getElementById("status");
const memory = document.getElementById("memory");
const frameLayout = document.getElementById("frame-layout");
const frameSegments = document.getElementById("frame-segments");
const words = document.getElementById("words");
const mode = document.getElementById("mode");
const trace = document.getElementById("trace");
const traceControl = document.getElementById("trace-control");
const traceExternal = document.getElementById("trace-external");
const traceFilter = document.getElementById("trace-filter");
const traceThread = document.getElementById("trace-thread");
const traceExport = document.getElementById("trace-export");
const traceStatus = document.getElementById("trace-status");
const traceEvents = document.getElementById("trace-events");
const pending = new Map();
let revision;
let change;
let focusFrame;
let threadKey;
let focusThread;
let journal = { events: [] };
let vmControls = false;

const waitTypes = {
    join: "thread join",
    mutex: "mutex",
    channelSend: "send to channel",
    channelReceive: "receive from channel",
    semaphore: "semaphore",
    barrier: "barrier",
};

const eventKinds = {
    call: ["calls", "Call"],
    return: ["calls", "Return"],
    threadStart: ["threads", "Thread started"],
    threadExit: ["threads", "Thread exited"],
    waitStart: ["waits", "Waiting"],
    waitEnd: ["waits", "Wait ended"],
    hostCall: ["external", "Host service"],
    foreignCall: ["external", "DLL/shared library"],
    pause: ["debugger", "Paused"],
    resume: ["debugger", "Resumed"],
};

function message(type, id, offset) {
    vscode.postMessage({ type, id, revision, offset });
}

function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
}

function button(text, action, hint) {
    const item = element("button", text);
    item.type = "button";
    if (hint) item.setAttribute("aria-label", hint);
    item.addEventListener("click", action);
    return item;
}

function showThreads(threads, selected) {
    const key = JSON.stringify([threads, selected, vmControls]);
    if (key === threadKey) return;
    threadKey = key;
    const focused = focusThread ?? (threadList.contains(document.activeElement)
        ? Number(document.activeElement.dataset.threadId) : undefined);
    threadSection.hidden = !threads.length;
    threadList.replaceChildren();
    const byId = new Map(threads.map(item => [item.id, item]));
    const active = byId.get(selected);
    threadActions.hidden = !vmControls || !active;
    for (const control of threadActions.querySelectorAll("[data-action]")) {
        control.disabled = !active || (control.dataset.action === "pause" ? active.paused || !!active.wait : !active.paused);
    }
    const select = id => {
        focusThread = id;
        message("selectThread", id);
    };
    for (const item of threads) {
        const row = element("li");
        const control = button(item.name, () => select(item.id));
        control.dataset.threadId = item.id;
        control.setAttribute("aria-pressed", String(item.id === selected));
        const waiting = item.wait;
        const label = item.paused ? "Paused" : waiting ? "Waiting" : "Not paused";
        row.append(control, element("span", label, "thread-state"));
        if (waiting) {
            const detail = element("div", "Waiting for " + (waitTypes[waiting.kind] ?? waiting.kind) + " #" + waiting.handle, "wait-edge");
            const target = byId.get(waiting.targetThreadId);
            if (target) detail.append(button("→ " + target.name, () => select(target.id), "Follow wait to " + target.name));
            row.append(detail);
        }
        threadList.append(row);
        if (item.id === focused) {
            control.focus({ preventScroll: true });
            focusThread = undefined;
        }
    }
    if (threads.length) focusThread = undefined;
}

function memoryLabel(range) {
    if (!range) return "—";
    if (range.length === 0) return "0 slots";
    const end = range.slot + range.length - 1;
    const cells = range.length === 1 ? "Slot " + range.slot : "Slots " + range.slot + "–" + end;
    return range.referenceSlot === undefined ? cells : range.referenceSlot + " → " + cells;
}

function showWords(data) {
    words.hidden = false;
    words.replaceChildren();
    const header = element("div", undefined, "word-controls");
    const title = element("h2", data.name + " · " + memoryLabel(data.region));
    title.id = "words-title";
    const close = button("Close", () => {
        words.hidden = true;
        message("closeMemory");
    });
    header.append(title, close);
    const table = element("table");
    const head = table.createTHead().insertRow();
    for (const label of ["VM slot", "Hex word", "Raw value"]) {
        const cell = element("th", label);
        cell.scope = "col";
        head.append(cell);
    }
    const body = table.createTBody();
    for (const word of data.words) {
        const row = body.insertRow();
        row.insertCell().textContent = String(word.slot);
        const hex = row.insertCell();
        hex.textContent = "0x" + word.hex;
        if (word.previousHex !== undefined) {
            row.classList.add("changed");
            hex.append(element("span", "was 0x" + word.previousHex, "previous-value"));
        }
        row.insertCell().textContent = word.value;
    }
    const controls = element("div", undefined, "word-controls");
    const previous = button("Previous", () => message("memory", data.id, Math.max(0, data.offset - 16)));
    previous.disabled = data.offset === 0;
    const next = button("Next", () => message("memory", data.id, data.offset + data.words.length));
    next.disabled = data.offset + data.words.length >= data.region.length;
    controls.append(previous, next);
    words.append(header);
    if (data.region.nativeAddress) words.append(element("p", "Native address: " + data.region.nativeAddress));
    words.append(table, controls);
}

function showLayout(frame, scopes) {
    frameSegments.replaceChildren();
    frameLayout.hidden = true;
    if (!frame || !Number.isInteger(frame.slot) || !Number.isInteger(frame.endSlot) || frame.endSlot <= frame.slot) return;
    const start = frame.slot;
    const end = frame.endSlot;
    const ranges = [];
    for (const scope of scopes) {
        if (scope.name === "Globals") continue;
        for (const row of scope.rows) {
            if (!row.memory || !row.memory.length) continue;
            const indirect = row.memory.referenceSlot !== undefined;
            const slot = indirect ? row.memory.referenceSlot : row.memory.slot;
            const length = indirect ? 1 : row.memory.length;
            if (slot >= start && slot + length <= end) ranges.push({ row, slot, length, indirect });
        }
    }
    ranges.sort((a, b) => a.slot - b.slot || b.length - a.length);
    if (!ranges.length) return;
    let cursor = start;
    const gap = (first, length) => {
        if (length <= 0) return;
        const part = element("span", undefined, "slot-gap");
        part.style.flexGrow = length;
        part.title = memoryLabel({ slot: first, length }) + " · no visible variable";
        part.setAttribute("aria-label", part.title);
        frameSegments.append(part);
    };
    for (const { row, slot, length, indirect } of ranges) {
        if (slot < cursor) continue; // An overlapping name is still shown in the variable list below.
        gap(cursor, slot - cursor);
        const label = row.name + (indirect ? " ↗" : "");
        const part = button(label, () => message("memory", row.id, 0), row.name + " · " + memoryLabel({ slot, length }));
        part.title = part.getAttribute("aria-label");
        part.style.flexGrow = length;
        frameSegments.append(part);
        cursor = slot + length;
    }
    gap(cursor, end - cursor);
    frameLayout.hidden = false;
}

function requestChildren(item, list, offset) {
    if (pending.has(item.id)) return;
    pending.set(item.id, { list, item });
    message("expand", item.id, offset);
}

function fillChildren(list, rows, item, offset = 0) {
    list.dataset.offset = offset;
    list.replaceChildren(...rows.map(variableRow));
    if (!rows.length) list.append(element("li", "No items."));
    if (offset > 0 || item.childCount > rows.length) {
        const page = element("li", undefined, "child-page");
        const previous = button("Previous items", () => requestChildren(item, list, Math.max(0, offset - 64)));
        const next = button("Next items", () => requestChildren(item, list, offset + rows.length));
        previous.disabled = offset === 0;
        next.disabled = rows.length === 0 || offset + rows.length >= item.childCount;
        page.append(previous, element("span", (offset + 1) + "–" + (offset + rows.length) + " of " + item.childCount), next);
        list.append(page);
    }
}

function renderTrace() {
    traceControl.disabled = Boolean(journal.final);
    traceExternal.disabled = Boolean(journal.enabled || journal.final);
    if (traceExternal.disabled) traceExternal.checked = Boolean(journal.external);
    traceControl.textContent = journal.final ? "Session ended" : journal.enabled ? "Stop recording" : "Start recording";
    traceStatus.textContent = journal.final ? "Session ended · " + journal.total + " events" : journal.enabled
        ? "Recording · " + journal.total + " events"
        : journal.total ? "Recording stopped · " + journal.total + " events" : "Record calls, returns and thread events while the VM runs.";
    if (journal.discarded) traceStatus.textContent += " · " + journal.discarded + " older events discarded";
    const filter = traceFilter.value;
    const selectedThread = traceThread.value;
    const threadNames = new Map(journal.events.map(event => [String(event.threadId), event.threadName]));
    traceThread.replaceChildren(new Option("All", ""));
    for (const [id, name] of threadNames) traceThread.add(new Option(name, id));
    traceThread.value = threadNames.has(selectedThread) ? selectedThread : "";
    traceExport.disabled = !journal.events.length;
    const entries = [];
    for (const event of journal.events) {
        const [group, name] = eventKinds[event.kind] ?? ["", event.kind];
        if (filter && group !== filter) continue;
        if (traceThread.value && traceThread.value !== String(event.threadId)) continue;
        const entry = element("li");
        const resource = event.resource && (waitTypes[event.resource.kind] ?? event.resource.kind) + " #" + event.resource.handle;
        const duration = event.durationUs === undefined ? "" : event.durationUs + " μs";
        const label = [name, event.function, resource, event.detail, duration, event.failed && "Failed"].filter(Boolean).join(" · ");
        const location = event.source?.split(/[/\\]/).at(-1);
        const heading = event.source ? button(label, () => vscode.postMessage({
            type: "traceSource", id: event.id, token: journal.token,
        }), "Show source for " + label) : element("strong", label);
        entry.append(element("time", String(event.ms) + " ms"), heading,
            element("span", [event.threadName, location && location + ":" + event.line].filter(Boolean).join(" · ")));
        entries.push(entry);
    }
    traceEvents.replaceChildren(...entries.reverse());
}

function updateTrace(data) {
    const prior = !data.final && journal.generation === data.generation ? journal.events : [];
    journal = { ...data, events: [...prior, ...data.events].filter(event => event.id > data.discarded) };
    renderTrace();
}

function variableRow(item) {
    const container = element("li", undefined, "variable");
    const row = element("div", undefined, "variable-row");
    const previous = change && item.name === change.name && item.memory?.slot === change.slot
        ? change.previous : item.previous;
    if (previous !== undefined) row.classList.add("changed");
    const name = element("span", item.name, "name");
    const value = element("code", item.value, "value");
    if (previous !== undefined) value.append(element("span", "was " + previous, "previous-value"));
    const type = element("span", item.type ?? "", "type");
    const storage = item.memory
        ? button(memoryLabel(item.memory), () => message("memory", item.id, 0), "Inspect VM slots for " + item.name)
        : element("span", "—");
    if (item.memory?.nativeAddress) storage.title = item.memory.nativeAddress;
    storage.classList.add("storage");
    const label = element("div", undefined, "label");
    if (item.expandable) {
        const children = element("ul", undefined, "children");
        children.id = "children-" + item.id;
        children.hidden = !item.children;
        if (item.children) fillChildren(children, item.children, item, item.childOffset);
        const expand = button(children.hidden ? "▸" : "▾", () => {
            children.hidden = !children.hidden;
            expand.textContent = children.hidden ? "▸" : "▾";
            expand.setAttribute("aria-expanded", String(!children.hidden));
            if (children.hidden) {
                message("collapse", item.id);
            } else if (children.childElementCount) {
                message("reopen", item.id, Number(children.dataset.offset));
            } else {
                requestChildren(item, children, 0);
            }
        }, "Expand " + item.name);
        expand.setAttribute("aria-expanded", String(!children.hidden));
        expand.setAttribute("aria-controls", children.id);
        label.append(expand);
        container.append(row, children);
    } else {
        container.append(row);
    }
    label.append(name);
    row.append(label, value, type, storage);
    if (item.canEdit) row.append(button("Edit", () => message("edit", item.id), "Edit " + item.name));
    return container;
}

function show(state) {
    revision = state.revision;
    vmControls = state.mode === "vm";
    mode.textContent = state.mode === "native" ? "Windows native · Paused program state"
        : state.mode === "vm" || state.frame ? "Y VM · Paused program state" : "Paused program state";
    change = state.change;
    pending.clear();
    memory.replaceChildren();
    words.hidden = true;
    words.replaceChildren();
    showLayout(state.frame, state.scopes ?? []);
    showThreads(state.threads ?? [], state.threadId);
    stack.replaceChildren();
    stackSection.hidden = !state.stackFrames?.length;
    for (const item of state.stackFrames ?? []) {
        const entry = element("li");
        const place = item.source?.name ? " · " + item.source.name + ":" + item.line : "";
        const select = button(item.name + place, () => {
            focusFrame = item.id;
            message("selectFrame", item.id);
        });
        select.setAttribute("aria-pressed", String(item.id === state.frame?.id));
        const range = item.slot === undefined ? "" : item.endSlot === undefined ? "Base slot " + item.slot :
            memoryLabel({ slot: item.slot, length: item.endSlot - item.slot });
        select.append(element("span", range));
        entry.append(select);
        stack.append(entry);
        if (item.id === focusFrame) {
            select.focus();
            focusFrame = undefined;
        }
    }
    if (state.stackFrames) focusFrame = undefined;
    source.disabled = !state.frame?.source?.path;
    if (state.message) {
        status.textContent = state.message;
        return;
    }
    if (!state.frame) {
        status.textContent = "Pause the selected thread to inspect its stack and variables.";
        return;
    }
    const notes = [];
    if (state.frame.slot !== undefined) notes.push("Frame base: slot " + state.frame.slot + ".");
    if (state.mode === "native") notes.push("Y slots are shown when the debugger can resolve them.");
    else notes.push("Storage is shown in Y VM slots.");
    if (state.frameNotice) notes.push(state.frameNotice);
    if (state.baseline) notes.push("Changes compared with the previous observed pause at " + state.baseline + ".");
    if (state.totalFrames > state.stackFrames.length) notes.push("Showing the first " + state.stackFrames.length + " frames.");
    if (change) notes.push(change.name + ": " + change.previous + " → " + change.value);
    status.textContent = notes.join(" ");
    for (const scope of state.scopes) {
        const section = element("section");
        section.append(element("h2", scope.name));
        const list = element("ul");
        const ordered = [...scope.rows].sort((a, b) => (a.memory?.slot ?? Infinity) - (b.memory?.slot ?? Infinity));
        list.append(...ordered.map(variableRow));
        section.append(list);
        if (!scope.rows.length) section.append(element("p", "No variables in this scope."));
        if (scope.rows.length === 64) section.append(element("p", "Showing up to 64 variables."));
        memory.append(section);
    }
}

source.addEventListener("click", () => message("source"));
threadActions.addEventListener("click", event => {
    const action = event.target.dataset.action;
    if (action) vscode.postMessage({ type: "threadAction", action, revision });
});
window.addEventListener("message", ({ data }) => {
    if (data.type === "state") {
        trace.hidden = data.mode !== "vm";
        show(data);
    }
    if (data.type === "waiting") show({ message: "Waiting for the debugger…" });
    if (data.type === "threads" && data.revision === revision) showThreads(data.threads, data.threadId);
    if (data.type === "words" && data.revision === revision) showWords(data);
    if (data.type === "hideWords" && data.revision === revision) words.hidden = true;
    if (data.type === "trace") updateTrace(data);
    if (data.type === "traceReady") traceControl.disabled = Boolean(journal.final);
    if (data.type === "traceNotice") traceStatus.textContent = data.message;
    if (data.type === "traceReset") {
        trace.open = false;
        traceExternal.checked = false;
        journal = { events: [] };
        renderTrace();
    }
    if (data.type === "traceError") {
        traceControl.disabled = true;
        traceStatus.textContent = data.message;
    }
    if (data.type === "error") {
        status.textContent = data.message;
        pending.clear();
    }
    if (data.type === "children" && data.revision === revision) {
        const item = pending.get(data.id);
        if (!item) return;
        pending.delete(data.id);
        fillChildren(item.list, data.children, item.item, data.offset);
    }
});
trace.addEventListener("toggle", () => vscode.postMessage({ type: "traceOpen", open: trace.open }));
traceControl.addEventListener("click", () => {
    traceControl.disabled = true;
    vscode.postMessage({ type: "traceControl", enabled: !journal.enabled, external: traceExternal.checked });
});
traceFilter.addEventListener("change", renderTrace);
traceThread.addEventListener("change", renderTrace);
traceExport.addEventListener("click", () => vscode.postMessage({ type: "traceExport", token: journal.token }));
renderTrace();
vscode.postMessage({ type: "ready" });
