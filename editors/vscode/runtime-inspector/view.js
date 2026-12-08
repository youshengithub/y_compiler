"use strict";

const vscode = acquireVsCodeApi();
const thread = document.getElementById("thread");
const stack = document.getElementById("stack");
const stackSection = document.getElementById("stack-section");
const source = document.getElementById("source");
const status = document.getElementById("status");
const memory = document.getElementById("memory");
const pending = new Map();
let revision;
let change;
let focusFrame;

function message(type, id) {
    vscode.postMessage({ type, id, revision });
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

function choices(select, values, selected, fallback) {
    select.replaceChildren();
    if (!values.length || selected === undefined || selected === null) {
        const placeholder = new Option(fallback, "");
        placeholder.disabled = true;
        placeholder.selected = true;
        select.add(placeholder);
    }
    for (const item of values) select.add(new Option(item.label, item.id));
    if (selected !== undefined && selected !== null) select.value = selected;
    select.disabled = values.length === 0;
}

function memoryLabel(range) {
    if (!range) return "—";
    if (range.length === 0) return "0 slots";
    const end = range.slot + range.length - 1;
    return range.length === 1 ? "Slot " + range.slot : "Slots " + range.slot + "–" + end;
}

function variableRow(item) {
    const container = element("li", undefined, "variable");
    const row = element("div", undefined, "variable-row");
    if (change && item.name === change.name && item.memory?.slot === change.slot) row.classList.add("changed");
    const name = element("span", item.name, "name");
    const value = element("code", item.value, "value");
    const type = element("span", item.type ?? "", "type");
    const storage = element("span", memoryLabel(item.memory), "storage");
    const label = element("div", undefined, "label");
    if (item.expandable) {
        const children = element("ul", undefined, "children");
        children.id = "children-" + item.id;
        children.hidden = true;
        const expand = button("▸", () => {
            children.hidden = !children.hidden;
            expand.textContent = children.hidden ? "▸" : "▾";
            expand.setAttribute("aria-expanded", String(!children.hidden));
            if (!children.hidden && !pending.has(item.id) && !children.childElementCount) {
                pending.set(item.id, { children, count: item.childCount });
                message("expand", item.id);
            }
        }, "Expand " + item.name);
        expand.setAttribute("aria-expanded", "false");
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
    change = state.change;
    pending.clear();
    memory.replaceChildren();
    choices(thread, (state.threads ?? []).map(item => ({
        id: item.id, label: item.name + " · " + (item.paused ? "Paused" : "Not paused"),
    })), state.threadId, "Select a thread");
    stack.replaceChildren();
    stackSection.hidden = !state.stackFrames?.length;
    for (const item of state.stackFrames ?? []) {
        const entry = element("li");
        const select = button(item.name + " · " + item.source.name + ":" + item.line, () => {
            focusFrame = item.id;
            message("selectFrame", item.id);
        });
        select.setAttribute("aria-pressed", String(item.id === state.frame?.id));
        select.append(element("span", "Base slot " + item.slot));
        entry.append(select);
        stack.append(entry);
        if (item.id === focusFrame) {
            select.focus();
            focusFrame = undefined;
        }
    }
    if (state.stackFrames) focusFrame = undefined;
    source.disabled = !state.frame;
    if (state.message) {
        status.textContent = state.message;
        return;
    }
    if (!state.frame) {
        status.textContent = "Pause the selected thread to inspect its stack and variables.";
        return;
    }
    const notes = ["Frame base: slot " + state.frame.slot + ". Storage is shown in Y VM slots."];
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

thread.addEventListener("change", () => message("selectThread", Number(thread.value)));
source.addEventListener("click", () => message("source"));
window.addEventListener("message", ({ data }) => {
    if (data.type === "state") show(data);
    if (data.type === "waiting") show({ message: "Waiting for the debugger…" });
    if (data.type === "error") {
        status.textContent = data.message;
        pending.clear();
    }
    if (data.type === "children" && data.revision === revision) {
        const item = pending.get(data.id);
        if (!item) return;
        pending.delete(data.id);
        item.children.append(...data.children.map(variableRow));
        if (!data.children.length) item.children.append(element("li", "No items."));
        if (item.count > data.children.length) item.children.append(element("li", "Showing the first " + data.children.length + " items."));
    }
});
vscode.postMessage({ type: "ready" });
