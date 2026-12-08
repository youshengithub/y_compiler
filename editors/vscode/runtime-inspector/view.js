"use strict";

const vscode = acquireVsCodeApi();
const threadSection = document.getElementById("thread-section");
const threadList = document.getElementById("threads");
const threadActions = document.getElementById("thread-actions");
const threadWaitChain = document.getElementById("wait-chain");
const stack = document.getElementById("stack");
const stackAddresses = document.getElementById("stack-addresses");
const stackSection = document.getElementById("stack-section");
const source = document.getElementById("source");
const status = document.getElementById("status");
const memory = document.getElementById("memory");
const variableTools = document.getElementById("variable-tools");
const variableQuery = document.getElementById("variable-query");
const variableChangeOption = document.getElementById("variable-change-option");
const variableChanged = document.getElementById("variable-changed");
const variableChangeLabel = document.getElementById("variable-change-label");
const pinBaseline = document.getElementById("pin-baseline");
const variableCount = document.getElementById("variable-count");
const frameLayout = document.getElementById("frame-layout");
const frameSegments = document.getElementById("frame-segments");
const words = document.getElementById("words");
const mode = document.getElementById("mode");
const inspectorNav = document.getElementById("inspector-nav");
const trace = document.getElementById("trace");
const traceControl = document.getElementById("trace-control");
const traceExternal = document.getElementById("trace-external");
const traceFilter = document.getElementById("trace-filter");
const traceThread = document.getElementById("trace-thread");
const traceOrder = document.getElementById("trace-order");
const traceExport = document.getElementById("trace-export");
const traceStatus = document.getElementById("trace-status");
const traceEvents = document.getElementById("trace-events");
const traceOverview = document.getElementById("trace-lanes");
const traceSelection = document.getElementById("trace-selection");
const traceSelectionLabel = document.getElementById("trace-selection-label");
const traceClearSelection = document.getElementById("trace-clear-selection");
const pending = new Map();
let revision;
let change;
let focusFrame;
let focusScope;
let threadKey;
let traceThreadKey;
let focusThread;
let journal = { events: [] };
let traceWindow;
let vmControls = false;
let baselinePinned = false;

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

function waitLabel(wait) {
    return (waitTypes[wait.kind] ?? wait.kind) + " #" + wait.handle;
}

function showWaitChain(threads, selected, select) {
    threadWaitChain.hidden = !threads.get(selected)?.wait;
    threadWaitChain.replaceChildren();
    if (threadWaitChain.hidden) return;
    const { steps, cycle } = waitChain(threads, selected);
    const list = element("ol", undefined, "wait-chain-steps");
    for (const [index, step] of steps.entries()) {
        const row = element("li");
        if (index === 0) row.append(element("strong", step.name));
        else row.append(button(step.name, () => select(step.id), "Inspect " + step.name));
        const next = steps[index + 1] ?? cycle;
        if (step.wait) row.append(element("span", "waits for " + waitLabel(step.wait)
            + (next ? " →" : ""), "thread-state"));
        else row.append(element("span", step.paused ? "Paused in debugger" : "Not paused", "thread-state"));
        list.append(row);
    }
    if (cycle) {
        const row = element("li", undefined, "wait-cycle");
        row.append(button(cycle.name, () => select(cycle.id), "Inspect " + cycle.name),
            element("strong", "Circular wait"));
        list.append(row);
    }
    threadWaitChain.append(element("h3", "Wait chain"), list);
}

function showThreads(threads, selected) {
    const key = JSON.stringify([threads, selected, vmControls]);
    if (key === threadKey) return;
    threadKey = key;
    const focused = focusThread ?? (threadList.contains(document.activeElement)
        ? Number(document.activeElement.dataset.threadId) : undefined);
    threadSection.hidden = !threads.length;
    inspectorNav.querySelector('[data-section="thread-section"]').disabled = threadSection.hidden;
    threadList.replaceChildren();
    const byId = new Map(threads.map(item => [item.id, item]));
    const active = byId.get(selected);
    threadActions.hidden = !vmControls || !active;
    for (const control of threadActions.querySelectorAll("[data-action]")) {
        control.disabled = !active || (control.dataset.action === "pause" ? active.paused || !!active.wait : !active.paused);
    }
    const select = id => {
        if (id === selected) return;
        focusThread = id;
        message("selectThread", id);
    };
    showWaitChain(byId, selected, select);
    for (const item of threads) {
        const row = element("li");
        const control = button(item.name, () => select(item.id));
        control.dataset.threadId = item.id;
        control.setAttribute("aria-pressed", String(item.id === selected));
        const waiting = item.wait;
        const label = item.paused ? "Paused" : waiting ? "Waiting" : "Not paused";
        row.append(control, element("span", label, "thread-state"));
        if (waiting) {
            const detail = element("div", "Waiting for " + waitLabel(waiting), "wait-edge");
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

function selectFrame(id) {
    focusFrame = id;
    message("selectFrame", id);
}

function showStackAddresses(frames, selected) {
    stackAddresses.replaceChildren();
    const ordered = frames.filter(frame => Number.isInteger(frame.slot) && Number.isInteger(frame.endSlot)
        && frame.endSlot > frame.slot).sort((a, b) => a.slot - b.slot);
    stackAddresses.hidden = ordered.length < 2;
    if (stackAddresses.hidden) return;
    let cursor = ordered[0].slot;
    for (const frame of ordered) {
        if (frame.slot < cursor) continue;
        if (cursor < frame.slot) {
            const separator = element("span", undefined, "slot-gap");
            separator.style.flexGrow = frame.slot - cursor;
            separator.title = memoryLabel({ slot: cursor, length: frame.slot - cursor }) + " · Between visible frames";
            stackAddresses.append(separator);
        }
        const length = frame.endSlot - frame.slot;
        const hint = frame.name + " · " + memoryLabel({ slot: frame.slot, length });
        const block = button(frame.name, () => selectFrame(frame.id), hint);
        block.style.flexGrow = length;
        block.title = hint;
        block.dataset.frameId = frame.id;
        block.setAttribute("aria-pressed", String(frame.id === selected));
        stackAddresses.append(block);
        cursor = frame.endSlot;
    }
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

function formatTime(us) {
    return us < 1000 ? us + " μs" : (us / 1000).toLocaleString(undefined, { maximumFractionDigits: 2 }) + " ms";
}

function traceEventLabel(event, waits) {
    const name = eventKinds[event.kind]?.[1] ?? event.kind;
    const resource = event.resource && waitLabel(event.resource);
    const duration = eventDuration(event, waits);
    return [name, event.function, resource, event.detail === event.function ? "" : event.detail,
        duration === undefined ? "" : formatTime(duration),
        event.failed && "Failed"].filter(Boolean).join(" · ");
}

function inTraceWindow(event) {
    return traceWindow && event.threadId === traceWindow.threadId
        && event.id >= traceWindow.first && event.id <= traceWindow.last;
}

function showTraceLanes(events, waits) {
    const focused = traceOverview.contains(document.activeElement) ? Number(document.activeElement.dataset.eventId) : undefined;
    const chart = traceLanes(journal.events, events, journal.discarded, waits);
    traceOverview.hidden = !chart;
    traceOverview.replaceChildren();
    if (!chart) return;
    const axis = element("div", undefined, "trace-axis");
    axis.append(element("span", formatTime(chart.start)), element("span", formatTime(chart.end)));
    traceOverview.append(axis);
    let focus;
    for (const row of chart.rows) {
        const lane = element("div", undefined, "trace-lane");
        const track = element("div", undefined, "trace-track");
        lane.append(element("span", row.name, "trace-lane-name"), track);
        for (const span of row.spans) {
            const bar = element("span", undefined, "trace-span " + span.kind);
            bar.classList.toggle("partial", span.open || span.clipped);
            bar.style.setProperty("--left", (span.from * 100) + "%");
            bar.style.setProperty("--width", ((span.to - span.from) * 100) + "%");
            bar.setAttribute("aria-hidden", "true");
            track.append(bar);
        }
        for (const [bucket, group] of row.points) {
            const first = group[0];
            const last = group.at(-1);
            const time = formatTime(eventTime(first)) + (first === last ? "" : "–" + formatTime(eventTime(last)));
            const title = row.name + " · " + time + " · "
                + (first === last ? traceEventLabel(first, waits) : group.length + " events");
            const marker = button(group.length > 1 ? String(group.length) : "", () => {
                traceWindow = { threadId: row.id, name: row.name, time, first: first.id, last: last.id };
                renderTrace();
            }, title);
            marker.className = "trace-marker";
            marker.dataset.eventId = first.id;
            marker.dataset.group = group.every(event => event.kind === first.kind) ? eventKinds[first.kind]?.[0] ?? "" : "";
            marker.style.setProperty("--left", ((bucket + 0.5) / bucketCount * 100) + "%");
            marker.title = title;
            marker.setAttribute("aria-pressed", String(group.some(inTraceWindow)));
            if (group.some(event => event.id === focused)) focus = marker;
            track.append(marker);
        }
        traceOverview.append(lane);
    }
    const key = element("p", undefined, "trace-key");
    key.append(element("span", "Wait", "wait"), element("span", "Host or DLL call", "external"),
        element("span", "Dashed · Only part of the interval is recorded"));
    traceOverview.append(key);
    focus?.focus({ preventScroll: true });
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
    const key = JSON.stringify([...threadNames]);
    if (key !== traceThreadKey) {
        traceThreadKey = key;
        traceThread.replaceChildren(new Option("All", ""));
        for (const [id, name] of threadNames) traceThread.add(new Option(name, id));
        traceThread.value = threadNames.has(selectedThread) ? selectedThread : "";
    }
    traceExport.disabled = !journal.events.length;
    const visible = journal.events.filter(event => (!filter || eventKinds[event.kind]?.[0] === filter)
        && (!traceThread.value || traceThread.value === String(event.threadId)));
    if (traceWindow && !visible.some(inTraceWindow)) traceWindow = undefined;
    const waits = waitIntervals(journal.events);
    showTraceLanes(visible, waits);
    traceSelection.hidden = !traceWindow;
    traceSelectionLabel.textContent = traceWindow ? traceWindow.name + " · " + traceWindow.time : "";
    const listed = (traceWindow ? visible.filter(inTraceWindow) : [...visible]).reverse();
    if (traceOrder.value === "duration") {
        listed.sort((a, b) => (eventDuration(b, waits) ?? -1) - (eventDuration(a, waits) ?? -1));
    }
    const entries = [];
    for (const event of listed) {
        const entry = element("li");
        const label = traceEventLabel(event, waits);
        const location = event.source?.split(/[/\\]/).at(-1);
        const heading = event.source ? button(label, () => vscode.postMessage({
            type: "traceSource", id: event.id, token: journal.token,
        }), "Show source for " + label) : element("strong", label);
        entry.append(element("time", formatTime(eventTime(event))), heading,
            element("span", [event.threadName, location && location + ":" + event.line].filter(Boolean).join(" · ")));
        entries.push(entry);
    }
    traceEvents.replaceChildren(...entries);
}

function updateTrace(data) {
    if (journal.generation !== data.generation) traceWindow = undefined;
    const prior = !data.final && journal.generation === data.generation ? journal.events : [];
    journal = { ...data, events: [...prior, ...data.events].filter(event => event.id > data.discarded) };
    renderTrace();
}

function filterVariables() {
    if (variableTools.hidden) return;
    const query = variableQuery.value.trim().toLocaleLowerCase();
    const changedOnly = !variableChangeOption.hidden && variableChanged.checked;
    let checked = 0;
    let matched = 0;
    function filterLevel(list) {
        let visible = false;
        for (const item of list.children) {
            if (!item.classList.contains("variable")) continue;
            checked++;
            const matches = (!changedOnly || item.dataset.changed === "true") && item.variableSearch.includes(query);
            if (matches) matched++;
            const children = item.querySelector(":scope > .children:not([hidden])");
            const descendant = children ? filterLevel(children) : false;
            item.hidden = !matches && !descendant;
            visible ||= !item.hidden;
        }
        return visible;
    }
    for (const list of memory.querySelectorAll(":scope > section > ul")) filterLevel(list);
    const filtering = Boolean(query || changedOnly);
    variableCount.textContent = filtering ? (matched + " of " + checked + " loaded variables match") : "";
}

function variableRow(item) {
    const container = element("li", undefined, "variable");
    const row = element("div", undefined, "variable-row");
    const previous = !baselinePinned && change && item.name === change.name && item.memory?.slot === change.slot
        ? change.previous : item.previous;
    container.variableSearch = [item.name, item.type, item.value, previous].filter(value => value !== undefined)
        .join("\n").toLocaleLowerCase();
    container.dataset.changed = String(previous !== undefined);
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
            filterVariables();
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
    mode.textContent = state.mode === "native" ? "Windows native · Runtime state"
        : state.mode === "vm" || state.frame ? "Y VM · Runtime state" : "Runtime state";
    change = state.change;
    pending.clear();
    variableTools.hidden = !state.scopes?.some(scope => scope.rows.length);
    inspectorNav.querySelector('[data-section="variable-tools"]').disabled = variableTools.hidden;
    variableChangeOption.hidden = !vmControls;
    baselinePinned = state.baselinePinned === true;
    variableChangeLabel.textContent = baselinePinned ? "Changed since pinned pause" : "Changed since last pause";
    pinBaseline.hidden = !state.canPinBaseline;
    pinBaseline.textContent = baselinePinned ? "Use previous pause" : "Pin this pause";
    pinBaseline.setAttribute("aria-pressed", String(baselinePinned));
    memory.replaceChildren();
    words.hidden = true;
    words.replaceChildren();
    showLayout(state.frame, state.scopes ?? []);
    showThreads(state.threads ?? [], state.threadId);
    stack.replaceChildren();
    stackSection.hidden = !state.stackFrames?.length;
    showStackAddresses(state.stackFrames ?? [], state.frame?.id);
    for (const item of state.stackFrames ?? []) {
        const entry = element("li");
        const place = item.source?.name ? " · " + item.source.name + ":" + item.line : "";
        const select = button(item.name + place, () => selectFrame(item.id));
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
        const waiting = state.threads?.find(thread => thread.id === state.threadId)?.wait;
        status.textContent = waiting ? "The selected thread is waiting for " + waitLabel(waiting) + "."
            : "Pause the selected thread to inspect its stack and variables.";
        return;
    }
    const notes = [];
    if (state.frame.slot !== undefined) notes.push("Frame base: slot " + state.frame.slot + ".");
    if (state.mode === "native") notes.push("Y slots are shown when the debugger can resolve them.");
    else notes.push("Storage is shown in Y VM slots.");
    if (state.frameNotice) notes.push(state.frameNotice);
    if (state.baseline) notes.push("Comparing with the " + (baselinePinned ? "pinned" : "previous observed")
        + " pause at " + state.baseline + ".");
    if (state.totalFrames > state.stackFrames.length) notes.push("Showing the first " + state.stackFrames.length + " frames.");
    if (change) notes.push(change.name + ": " + change.previous + " → " + change.value);
    status.textContent = notes.join(" ");
    for (const [id, scope] of state.scopes.entries()) {
        const section = element("section");
        section.append(element("h2", scope.name));
        const list = element("ul");
        const ordered = [...scope.rows].sort((a, b) => (a.memory?.slot ?? Infinity) - (b.memory?.slot ?? Infinity));
        list.append(...ordered.map(variableRow));
        section.append(list);
        if (!scope.rows.length) section.append(element("p", "No variables in this scope."));
        const end = scope.offset + scope.rows.length;
        const hasMore = scope.total === undefined ? scope.rows.length === 64 : end < scope.total;
        if (scope.offset > 0 || hasMore) {
            const page = element("div", undefined, "child-page scope-pagination");
            const turn = direction => {
                focusScope = { id, direction };
                message("scopePage", id, scope.offset + direction * 64);
            };
            const previous = button("Previous variables", () => turn(-1));
            const next = button("Next variables", () => turn(1));
            previous.disabled = scope.offset === 0;
            next.disabled = !hasMore;
            const range = scope.rows.length ? (scope.offset + 1) + "–" + end : "Empty page";
            page.append(previous, element("span", range + (scope.total === undefined ? "" : " of " + scope.total)), next);
            section.append(page);
            if (focusScope?.id === id) {
                const requested = focusScope.direction > 0 ? next : previous;
                const alternate = requested === next ? previous : next;
                queueMicrotask(() => (requested.disabled ? alternate : requested).focus({ preventScroll: true }));
                focusScope = undefined;
            }
        }
        memory.append(section);
    }
    focusScope = undefined;
    filterVariables();
}

source.addEventListener("click", () => message("source"));
inspectorNav.addEventListener("click", event => {
    const target = document.getElementById(event.target.dataset.section);
    if (!target || target.hidden) return;
    if (target === trace) trace.open = true;
    const focus = target === trace ? trace.querySelector("summary") : target;
    target.scrollIntoView({ block: "start" });
    focus.focus({ preventScroll: true });
});
threadActions.addEventListener("click", event => {
    const action = event.target.dataset.action;
    if (action) vscode.postMessage({ type: "threadAction", action, revision });
});
window.addEventListener("message", ({ data }) => {
    if (data.type === "state") {
        trace.hidden = data.mode !== "vm";
        inspectorNav.querySelector('[data-section="trace"]').disabled = trace.hidden;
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
        traceWindow = undefined;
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
        filterVariables();
    }
});
variableQuery.addEventListener("input", filterVariables);
variableChanged.addEventListener("change", filterVariables);
pinBaseline.addEventListener("click", () => vscode.postMessage({ type: "pinBaseline", revision, pinned: !baselinePinned }));
trace.addEventListener("toggle", () => vscode.postMessage({ type: "traceOpen", open: trace.open }));
traceControl.addEventListener("click", () => {
    traceControl.disabled = true;
    vscode.postMessage({ type: "traceControl", enabled: !journal.enabled, external: traceExternal.checked });
});
function clearTraceWindow() {
    traceWindow = undefined;
    renderTrace();
}
traceFilter.addEventListener("change", clearTraceWindow);
traceThread.addEventListener("change", clearTraceWindow);
traceOrder.addEventListener("change", renderTrace);
traceClearSelection.addEventListener("click", () => {
    clearTraceWindow();
    traceFilter.focus();
});
traceExport.addEventListener("click", () => vscode.postMessage({ type: "traceExport", token: journal.token }));
renderTrace();
vscode.postMessage({ type: "ready" });
