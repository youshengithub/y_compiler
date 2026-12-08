"use strict";

const { randomBytes } = require("node:crypto");
const vscode = require("vscode");
const { PauseHistory } = require("./runtime-inspector/history");

const pageSize = 64;
const executionCommands = new Set(["continue", "next", "stepIn", "stepOut", "disconnect", "terminate"]);

function registerRuntimeInspector(context, nativeLocals) {
    const history = new PauseHistory();
    let panel;
    let ready = false;
    let serial = 0;
    let timer;
    let threadTimer;
    let threadRefreshPending = false;
    let traceSequence = 0;
    let traceReading = false;
    let traceSession;
    let traceOpen = false;
    let traceAfter = 0;
    let traceArchived = false;
    let traceJournal;
    let traceToken = 0;
    let current;
    let selection = {};
    let memorySelection;

    function send(message) {
        if (ready && panel) void panel.webview.postMessage(message);
    }

    function invalidate() {
        serial++;
        current = undefined;
        send({ type: "waiting" });
    }

    function schedule() {
        clearTimeout(timer);
        if (ready && panel?.visible) timer = setTimeout(() => void refresh(), 40);
    }

    async function refreshThreads() {
        const view = current;
        if (!view || view.native || !panel?.visible || threadRefreshPending) return;
        threadRefreshPending = true;
        try {
            const { threads } = await view.session.customRequest("y/runtimeState", { threadsOnly: true });
            if (view === current) {
                view.threads = threads;
                send({ type: "threads", revision: serial, threads, threadId: selection.threadId });
            }
        } catch {
            // A terminated or replaced session will be processed by the debug tracker.
        } finally {
            threadRefreshPending = false;
        }
    }

    function resetTrace() {
        const previous = traceSession;
        traceSession = undefined;
        traceOpen = false;
        traceAfter = 0;
        traceSequence++;
        traceReading = false;
        traceArchived = false;
        traceJournal = undefined;
        traceToken++;
        if (previous) void previous.customRequest("y/runtimeTrace", { enabled: false }).catch(() => {});
        send({ type: "traceReset" });
    }

    function acceptTrace(result, final = false) {
        const previous = traceJournal;
        const same = previous?.generation === result.generation;
        const events = !final && same ? [...previous.events, ...result.events] : result.events;
        traceJournal = { ...result, final, events: events.filter(event => event.id > result.discarded) };
        const unchanged = same && previous.total === result.total && previous.enabled === result.enabled;
        if (final || !unchanged) send({ type: "trace", ...result, final, token: traceToken });
    }

    async function refreshTrace(enabled, external = false) {
        const session = vscode.debug.activeDebugSession;
        if (traceArchived || !panel?.visible || session?.type !== "y" || !traceOpen
                || (traceReading && enabled === undefined)) return;
        traceSession = session;
        traceReading = true;
        const sequence = ++traceSequence;
        try {
            const result = await session.customRequest("y/runtimeTrace", {
                after: enabled === true ? 0 : traceAfter,
                ...(enabled === undefined ? {} : { enabled, external }),
            });
            if (sequence !== traceSequence) return;
            traceAfter = result.total;
            acceptTrace(result);
            if (enabled !== undefined) send({ type: "traceReady" });
        } catch (error) {
            if (sequence === traceSequence) {
                traceOpen = false;
                send({ type: "traceError", message: error.message });
            }
        } finally {
            if (sequence === traceSequence) traceReading = false;
        }
    }

    async function rows(view, reference, editable, path, start = 0) {
        const { variables } = await view.session.customRequest("variables", {
            variablesReference: reference, start, count: pageSize,
        });
        const result = [];
        for (const variable of variables) {
            const id = ++view.rowId;
            const variablePath = [...path, [variable.name, variable.yBinding ?? null]];
            const key = JSON.stringify(variablePath);
            const canEdit = editable && !variable.variablesReference && !!variable.yMemory
                && ["int", "bool", "real"].includes(variable.type)
                && !variable.presentationHint?.attributes?.includes("readOnly");
            const entry = { reference, variable, editable, canEdit, key, variablePath };
            view.rows.set(id, entry);
            const row = { id, name: variable.name, value: variable.value, type: variable.type,
                memory: variable.yMemory, canEdit, expandable: variable.variablesReference > 0,
                childCount: variable.indexedVariables ?? variable.namedVariables };
            if (row.expandable && view.expanded?.has(key)) {
                const saved = view.expanded.get(key);
                row.childOffset = row.childCount > saved ? saved : 0;
                row.children = await rows(view, variable.variablesReference, editable, variablePath, row.childOffset);
                replaceChildren(view, entry, row.children);
            }
            result.push(row);
        }
        return result;
    }

    function observe(view, items) {
        for (const item of items) {
            item.previous = history.observe(view.record, view.rows.get(item.id).key, item);
            if (item.children) observe(view, item.children);
        }
    }

    function replaceChildren(view, entry, children) {
        function discard(id) {
            for (const child of view.rows.get(id)?.children ?? []) discard(child);
            view.rows.delete(id);
        }
        for (const id of entry.children ?? []) discard(id);
        entry.children = children.map(row => row.id);
        if (view === current && view.memoryId !== undefined && !view.rows.has(view.memoryId)) {
            view.memoryRequest++;
            view.memoryId = undefined;
            memorySelection = undefined;
            send({type: "hideWords", revision: serial});
        }
    }

    async function openWords(view, id, entry, offset) {
        const request = ++view.memoryRequest;
        const memory = entry.native
            ? await nativeLocals.runtimeWords(entry.native, offset)
            : await view.session.customRequest("y/readVmSlots", {
                variablesReference: entry.reference, name: entry.variable.name, offset, count: 16,
            });
        if (view !== current || request !== view.memoryRequest || (view.native && !view.native.isCurrent())) return;
        view.memoryId = id;
        if (view.record) memorySelection = { record: view.record, key: entry.key, offset };
        const words = history.observeWords(view.record, entry.key, memory);
        send({ type: "words", revision: serial, id, name: entry.native?.name ?? entry.variable.name, ...memory, words });
    }

    function nativeRows(view, rows) {
        return rows.map(row => {
            const id = ++view.rowId;
            view.rows.set(id, { native: row });
            return { id, ...nativeLocals.runtimeRow(row) };
        });
    }

    async function refresh(change) {
        if (!panel || !ready) return;
        const request = ++serial;
        current = undefined;
        const session = vscode.debug.activeDebugSession;
        if (session?.type !== "y" && !nativeLocals.hasSession(session)) {
            send({ type: "state", mode: !session && traceArchived ? "vm" : undefined,
                message: "Start a Y VM or Windows Y Native debug session, then stop at a breakpoint." });
            return;
        }
        try {
            if (session.type !== "y") {
                const native = await nativeLocals.runtimeInspection(session, selection);
                if (!native || request !== serial || !native.isCurrent()) return;
                const {state} = native;
                selection = {threadId: state.threadId, frameId: state.frame?.id, scopeOffset: native.offset};
                const view = { session, frame: state.frame, native, rows: new Map(), rowId: 0, memoryRequest: 0 };
                const scopes = state.frame && !state.frameNotice ? [{name: "Y variables", rows: nativeRows(view, native.rows),
                    offset: native.offset, total: native.variableCount}] : [];
                view.scopes = scopes;
                current = view;
                send({ type: "state", revision: request, ...state, scopes, change });
                return;
            }
            const state = await session.customRequest("y/runtimeState", { threadId: selection.threadId });
            if (request !== serial) return;
            const frame = state.stackFrames.find(item => item.id === selection.frameId
                || (selection.activation !== undefined && item.activation === selection.activation)) ?? state.stackFrames[0];
            const activation = frame?.activation ?? (state.threadId === selection.threadId ? selection.activation : undefined);
            const sameFrame = frame && state.threadId === selection.threadId && frame.id === selection.frameId;
            const scopes = [];
            const prior = history.record(state.threadId, frame?.activation);
            const scopeOffsets = prior?.scopeOffsets ?? (sameFrame ? selection.scopeOffsets : undefined) ?? new Map();
            selection = { threadId: state.threadId, frameId: frame?.id, activation, scopeOffsets };
            const view = { session, frame, threads: state.threads, rows: new Map(), rowId: 0, memoryRequest: 0 };
            view.scopes = scopes;
            if (frame) {
                view.expanded = prior?.expanded;
                const response = await session.customRequest("scopes", { frameId: frame.id });
                for (const scope of response.scopes) {
                    const total = scope.namedVariables;
                    const saved = scopeOffsets.get(scope.name) ?? 0;
                    const offset = total !== undefined && saved >= total ? 0 : saved;
                    const variables = await rows(view, scope.variablesReference, scope.name === "Locals", [scope.name], offset);
                    if (request !== serial) return;
                    scopes.push({ name: scope.name, rows: variables, offset, total });
                }
            }
            if (request !== serial) return;
            if (frame) {
                view.record = history.capture(state.threadId, frame.activation, state.stopId,
                    frame.source.name + ":" + frame.line);
                if (view.record) {
                    view.record.scopeOffsets = scopeOffsets;
                    view.expanded = view.record.expanded;
                }
                for (const scope of scopes) observe(view, scope.rows);
            }
            current = view;
            send({ type: "state", revision: request, mode: "vm", ...state, frame, scopes, change,
                baseline: history.baseline(view.record)?.location,
                canPinBaseline: !!view.record, baselinePinned: !!view.record?.pinned });
            if (memorySelection && view.record === memorySelection.record) {
                const target = [...view.rows].find(([, entry]) => entry.key === memorySelection.key
                    && entry.variable.yMemory?.length > memorySelection.offset);
                if (target) void openWords(view, target[0], target[1], memorySelection.offset).catch(() => {});
            }
        } catch (error) {
            if (request === serial) {
                const message = /unsupported debug request/i.test(error.message)
                    ? "This Y compiler does not provide runtime inspection. Select a newer compiler in Y settings."
                    : error.message;
                send({ type: "state", mode: traceArchived ? "vm" : undefined, message });
            }
        }
    }

    async function handle(message) {
        if (message.type === "ready") {
            ready = true;
            schedule();
            return;
        }
        if (message.type === "traceOpen") {
            traceOpen = message.open === true;
            if (traceOpen) void refreshTrace();
            return;
        }
        if (message.type === "traceControl" && typeof message.enabled === "boolean") {
            void refreshTrace(message.enabled, message.external === true);
            return;
        }
        if (["traceSource", "traceExport"].includes(message.type) && message.token === traceToken && traceJournal) {
            try {
                if (message.type === "traceSource") {
                    const event = traceJournal.events.find(item => item.id === message.id);
                    if (event?.source && Number.isInteger(event.line) && event.line >= 1) {
                        const line = event.line - 1;
                        await vscode.window.showTextDocument(vscode.Uri.file(event.source), {
                            viewColumn: vscode.ViewColumn.One, preserveFocus: true,
                            selection: new vscode.Range(line, 0, line, 0),
                        });
                    }
                } else {
                    const snapshot = traceJournal;
                    const folder = vscode.workspace.workspaceFolders?.[0]?.uri;
                    const defaultUri = folder ? vscode.Uri.joinPath(folder, "y-runtime-trace.json") : undefined;
                    const destination = await vscode.window.showSaveDialog({ defaultUri, filters: { "JSON": ["json"] } });
                    if (destination) {
                        const contents = JSON.stringify({ format: "y-runtime-trace", version: 1, ...snapshot }, null, 2) + "\n";
                        await vscode.workspace.fs.writeFile(destination, Buffer.from(contents, "utf8"));
                        send({ type: "traceNotice", message: "Timeline saved." });
                    }
                }
            } catch (error) {
                send({ type: "traceNotice", message: error.message });
            }
            return;
        }
        const view = current;
        if (!view || message.revision !== serial) return;
        const entry = view.rows.get(message.id);
        const offset = message.offset ?? 0;
        const validOffset = Number.isInteger(offset) && offset >= 0;
        try {
            if (message.type === "selectThread" && Number.isInteger(message.id)) {
                selection = { threadId: message.id };
                memorySelection = undefined;
                invalidate();
                schedule();
            } else if (message.type === "selectFrame" && Number.isInteger(message.id)) {
                selection.frameId = message.id;
                selection.activation = undefined;
                memorySelection = undefined;
                invalidate();
                schedule();
            } else if (message.type === "pinBaseline" && view.record && typeof message.pinned === "boolean") {
                history.pin(view.record, message.pinned);
                await refresh();
            } else if (message.type === "scopePage" && Number.isInteger(message.id) && validOffset) {
                const scope = view.scopes[message.id];
                if (!scope || Math.abs(offset - scope.offset) !== pageSize
                        || (offset > scope.offset && offset >= (scope.total ?? scope.offset + scope.rows.length + 1))) return;
                if (view.native) selection.scopeOffset = offset;
                else selection.scopeOffsets.set(scope.name, offset);
                await refresh();
            } else if (message.type === "source" && view.frame?.source?.path) {
                const line = Math.max(0, view.frame.line - 1);
                await vscode.window.showTextDocument(vscode.Uri.file(view.frame.source.path), {
                    viewColumn: vscode.ViewColumn.One, preserveFocus: true,
                    selection: new vscode.Range(line, 0, line, 0),
                });
            } else if (message.type === "threadAction" && !view.native) {
                const thread = view.threads.find(item => item.id === selection.threadId);
                if (!thread) return;
                if (message.action === "pause" && !thread.paused && !thread.wait) {
                    await view.session.customRequest("pause", { threadId: thread.id });
                } else if (thread.paused && ["continue", "next", "stepIn", "stepOut"].includes(message.action)) {
                    await view.session.customRequest(message.action, { threadId: thread.id, singleThread: true });
                }
            } else if (message.type === "expand" && validOffset && entry?.native && view.native?.isCurrent()) {
                const children = await nativeLocals.runtimeChildren(entry.native, offset, pageSize);
                if (view === current && view.native.isCurrent()) {
                    const page = nativeRows(view, children);
                    replaceChildren(view, entry, page);
                    send({ type: "children", id: message.id, revision: serial, children: page, offset });
                }
            } else if (message.type === "expand" && validOffset && entry?.variable?.variablesReference > 0) {
                history.expand(view.record, entry.key, true, offset);
                const children = await rows(view, entry.variable.variablesReference, entry.editable, entry.variablePath, offset);
                if (view === current) {
                    observe(view, children);
                    replaceChildren(view, entry, children);
                    send({ type: "children", id: message.id, revision: serial, children, offset });
                }
            } else if (message.type === "collapse" && entry?.variable?.variablesReference > 0) {
                history.expand(view.record, entry.key, false);
            } else if (message.type === "reopen" && validOffset && entry?.variable?.variablesReference > 0) {
                history.expand(view.record, entry.key, true, offset);
            } else if (message.type === "memory" && entry && Number.isInteger(message.offset)
                    && (entry.variable?.yMemory || (entry.native && view.native?.isCurrent()))) {
                await openWords(view, message.id, entry, message.offset);
            } else if (message.type === "closeMemory") {
                view.memoryRequest++;
                view.memoryId = undefined;
                memorySelection = undefined;
            } else if (message.type === "edit" && entry?.native && view.native?.isCurrent()) {
                const row = nativeLocals.runtimeRow(entry.native);
                if (!row.canEdit) return;
                const input = await vscode.window.showInputBox({
                    title: "Edit " + row.name, value: row.value,
                    prompt: "Enter a " + row.type + " value for this paused native frame.",
                });
                if (input === undefined || view !== current || !view.native.isCurrent()) return;
                const value = await nativeLocals.runtimeEdit(entry.native, input);
                if (view === current && view.native.isCurrent()) {
                    await refresh({ name: row.name, previous: row.value, value, slot: row.memory.slot });
                }
            } else if (message.type === "edit" && entry?.canEdit) {
                const value = await vscode.window.showInputBox({
                    title: "Edit " + entry.variable.name, value: entry.variable.value,
                    prompt: "Enter a " + entry.variable.type + " value for this paused VM frame.",
                });
                if (value === undefined || view !== current) return;
                const result = await view.session.customRequest("setVariable", {
                    variablesReference: entry.reference, name: entry.variable.name, value,
                });
                if (view !== current) return;
                await refresh({ name: entry.variable.name, previous: entry.variable.value, value: result.value,
                    slot: entry.variable.yMemory.slot });
            }
        } catch (error) {
            if (view === current) send({ type: "error", message: error.message });
        }
    }

    context.subscriptions.push(
        vscode.commands.registerCommand("y.runtimeInspector", () => {
            if (panel) {
                panel.reveal(vscode.ViewColumn.Beside, true);
                return;
            }
            const root = vscode.Uri.joinPath(context.extensionUri, "runtime-inspector");
            panel = vscode.window.createWebviewPanel("y.runtimeInspector", "Y Runtime Inspector", {
                viewColumn: vscode.ViewColumn.Beside, preserveFocus: true,
            }, { enableScripts: true, retainContextWhenHidden: true, localResourceRoots: [root] });
            const webview = panel.webview;
            panel.onDidDispose(() => {
                ready = false;
                panel = undefined;
                invalidate();
                resetTrace();
                clearTimeout(timer);
                clearInterval(threadTimer);
            });
            threadTimer = setInterval(() => {
                void refreshThreads();
                void refreshTrace();
            }, 650);
            panel.onDidChangeViewState(schedule);
            webview.onDidReceiveMessage(message => void handle(message));
            const script = webview.asWebviewUri(vscode.Uri.joinPath(root, "view.js"));
            const timeline = webview.asWebviewUri(vscode.Uri.joinPath(root, "timeline.js"));
            const style = webview.asWebviewUri(vscode.Uri.joinPath(root, "view.css"));
            const nonce = randomBytes(16).toString("hex");
            webview.html = `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${webview.cspSource}; script-src 'nonce-${nonce}'">
  <link rel="stylesheet" href="${style}">
  <title>Y Runtime Inspector</title>
</head>
<body>
  <header>
    <h1>Y Runtime Inspector</h1><p id="mode">Runtime state</p>
    <nav id="inspector-nav" aria-label="Go to inspector section">
      <button type="button" data-section="thread-section" disabled>Threads</button>
      <button type="button" data-section="variable-tools" disabled>Variables</button>
      <button type="button" data-section="trace" disabled>Timeline</button>
    </nav>
  </header>
  <section id="thread-section" hidden tabindex="-1" aria-labelledby="threads-title">
    <h2 id="threads-title">Threads</h2>
    <ul id="threads"></ul>
    <div id="wait-chain" hidden></div>
  </section>
  <div class="navigation">
    <div id="thread-actions" role="group" aria-label="Control selected VM thread" hidden>
      <button type="button" data-action="pause">Pause thread</button>
      <button type="button" data-action="continue">Resume thread</button>
      <button type="button" data-action="next">Step over</button>
      <button type="button" data-action="stepIn">Step in</button>
      <button type="button" data-action="stepOut">Step out</button>
    </div>
    <button id="source" type="button" disabled>Show source</button>
  </div>
  <section id="stack-section" hidden aria-labelledby="stack-title">
    <h2 id="stack-title">Call stack</h2>
    <div id="stack-addresses" role="group" aria-label="Call frames in VM address order" hidden></div>
    <ol id="stack"></ol>
  </section>
  <p id="status" role="status">Connecting to the debugger…</p>
  <section id="frame-layout" hidden aria-labelledby="frame-layout-title">
    <h2 id="frame-layout-title">Stack storage</h2>
    <div id="frame-segments" aria-label="Variable slots in address order"></div>
    <p>Click a named block for its raw words. Gaps include slots with no visible variable.</p>
  </section>
  <section id="words" hidden aria-labelledby="words-title"></section>
  <div id="variable-tools" hidden tabindex="-1">
    <label>Find variables<input id="variable-query" type="search" placeholder="Name, value or type"></label>
    <label id="variable-change-option"><input id="variable-changed" type="checkbox"> <span id="variable-change-label">Changed since last pause</span></label>
    <button id="pin-baseline" type="button" aria-pressed="false" hidden>Pin this pause</button>
    <p id="variable-count" role="status"></p>
  </div>
  <main id="memory" aria-label="Variables and VM storage"></main>
  <details id="trace" hidden>
    <summary>VM execution timeline</summary>
    <div class="trace-controls">
      <button id="trace-control" type="button">Start recording</button>
      <label class="trace-option"><input id="trace-external" type="checkbox"> Host and DLL calls</label>
      <label>Events<select id="trace-filter">
        <option value="">All</option>
        <option value="calls">Calls and returns</option>
        <option value="threads">Thread starts and exits</option>
        <option value="waits">Synchronization waits</option>
        <option value="external">Host and DLL calls</option>
        <option value="debugger">Pauses and resumes</option>
      </select></label>
      <label>Thread<select id="trace-thread"><option value="">All</option></select></label>
      <label>List order<select id="trace-order">
        <option value="recent">Newest first</option>
        <option value="duration">Longest first</option>
      </select></label>
      <button id="trace-export" type="button" disabled>Export JSON…</button>
    </div>
    <p id="trace-status" role="status"></p>
    <div id="trace-lanes" hidden aria-label="Events by thread and time"></div>
    <div id="trace-selection" hidden>
      <p id="trace-selection-label" role="status"></p>
      <button id="trace-clear-selection" type="button">Clear time selection</button>
    </div>
    <ol id="trace-events" aria-label="Recorded VM events"></ol>
  </details>
  <script nonce="${nonce}" src="${timeline}"></script>
  <script nonce="${nonce}" src="${script}"></script>
</body>
</html>`;
        }),
        vscode.debug.onDidChangeActiveDebugSession(() => {
            if (vscode.debug.activeDebugSession || !traceArchived) resetTrace();
            history.clear();
            memorySelection = undefined;
            selection = {};
            invalidate();
            schedule();
        }),
        nativeLocals.onDidChangeTreeData(() => {
            if (current?.native && !current.native.isCurrent()) invalidate();
            if (nativeLocals.hasSession(vscode.debug.activeDebugSession)) schedule();
        }),
        vscode.debug.registerDebugAdapterTrackerFactory("y", {
            createDebugAdapterTracker(session) {
                return {
                    onWillReceiveMessage(message) {
                        if (session === vscode.debug.activeDebugSession && message.type === "request"
                                && executionCommands.has(message.command)) invalidate();
                    },
                    onDidSendMessage(message) {
                        if (session !== vscode.debug.activeDebugSession) return;
                        if (message.type === "event" && message.event === "y/traceFinished") {
                            traceArchived = true;
                            traceSequence++;
                            traceReading = false;
                            traceSession = undefined;
                            acceptTrace(message.body, true);
                        }
                        if ((message.type === "response" && executionCommands.has(message.command))
                                || (message.type === "event" && ["stopped", "thread", "terminated"].includes(message.event))) {
                            schedule();
                        }
                    },
                };
            },
        }),
        { dispose: () => { clearTimeout(timer); clearInterval(threadTimer); panel?.dispose(); } },
    );
}

module.exports = { registerRuntimeInspector };
