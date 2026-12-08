"use strict";

const { randomBytes } = require("node:crypto");
const vscode = require("vscode");

const pageSize = 64;
const executionCommands = new Set(["continue", "next", "stepIn", "stepOut", "disconnect", "terminate"]);

function registerRuntimeInspector(context) {
    let panel;
    let ready = false;
    let serial = 0;
    let timer;
    let current;
    let selection = {};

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

    async function rows(view, reference, editable) {
        const { variables } = await view.session.customRequest("variables", {
            variablesReference: reference, count: pageSize,
        });
        return variables.map(variable => {
            const id = ++view.rowId;
            const canEdit = editable && !variable.variablesReference && !!variable.yMemory
                && ["int", "bool", "real"].includes(variable.type)
                && !variable.presentationHint?.attributes?.includes("readOnly");
            view.rows.set(id, { reference, variable, editable, canEdit });
            return { id, name: variable.name, value: variable.value, type: variable.type,
                memory: variable.yMemory, canEdit, expandable: variable.variablesReference > 0,
                childCount: variable.indexedVariables ?? variable.namedVariables };
        });
    }

    async function refresh(change) {
        if (!panel || !ready) return;
        const request = ++serial;
        current = undefined;
        const session = vscode.debug.activeDebugSession;
        if (session?.type !== "y") {
            send({ type: "state", message: "Start a Y VM debug session, then stop at a breakpoint." });
            return;
        }
        try {
            const state = await session.customRequest("y/runtimeState", { threadId: selection.threadId });
            if (request !== serial) return;
            const frame = state.stackFrames.find(item => item.id === selection.frameId) ?? state.stackFrames[0];
            selection = { threadId: state.threadId, frameId: frame?.id };
            const view = { session, frame, rows: new Map(), rowId: 0 };
            const scopes = [];
            if (frame) {
                const response = await session.customRequest("scopes", { frameId: frame.id });
                for (const scope of response.scopes) {
                    scopes.push({ name: scope.name, rows: await rows(view, scope.variablesReference, scope.name === "Locals") });
                    if (request !== serial) return;
                }
            }
            if (request !== serial) return;
            current = view;
            send({ type: "state", revision: request, ...state, frame, scopes, change });
        } catch (error) {
            if (request === serial) {
                const message = /unsupported debug request/i.test(error.message)
                    ? "This Y compiler does not provide runtime inspection. Select a newer compiler in Y settings."
                    : error.message;
                send({ type: "state", message });
            }
        }
    }

    async function handle(message) {
        if (message.type === "ready") {
            ready = true;
            schedule();
            return;
        }
        const view = current;
        if (!view || message.revision !== serial) return;
        const entry = view.rows.get(message.id);
        try {
            if (message.type === "selectThread" && Number.isInteger(message.id)) {
                selection = { threadId: message.id };
                invalidate();
                schedule();
            } else if (message.type === "selectFrame" && Number.isInteger(message.id)) {
                selection.frameId = message.id;
                invalidate();
                schedule();
            } else if (message.type === "source" && view.frame?.source?.path) {
                const line = Math.max(0, view.frame.line - 1);
                await vscode.window.showTextDocument(vscode.Uri.file(view.frame.source.path), {
                    viewColumn: vscode.ViewColumn.One, preserveFocus: true,
                    selection: new vscode.Range(line, 0, line, 0),
                });
            } else if (message.type === "expand" && entry?.variable.variablesReference > 0) {
                const children = await rows(view, entry.variable.variablesReference, entry.editable);
                if (view === current) send({ type: "children", id: message.id, revision: serial, children });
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
                clearTimeout(timer);
            });
            panel.onDidChangeViewState(schedule);
            webview.onDidReceiveMessage(message => void handle(message));
            const script = webview.asWebviewUri(vscode.Uri.joinPath(root, "view.js"));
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
  <header><h1>Y Runtime Inspector</h1><p>Y VM · Paused program state</p></header>
  <div class="navigation">
    <label>Thread<select id="thread" disabled></select></label>
    <button id="source" type="button" disabled>Show source</button>
  </div>
  <section id="stack-section" hidden aria-labelledby="stack-title">
    <h2 id="stack-title">Call stack</h2>
    <ol id="stack"></ol>
  </section>
  <p id="status" role="status">Connecting to the debugger…</p>
  <main id="memory" aria-label="Variables and VM storage"></main>
  <script nonce="${nonce}" src="${script}"></script>
</body>
</html>`;
        }),
        vscode.debug.onDidChangeActiveDebugSession(() => {
            selection = {};
            invalidate();
            schedule();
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
                        if ((message.type === "response" && executionCommands.has(message.command))
                                || (message.type === "event" && ["stopped", "thread", "terminated"].includes(message.event))) {
                            schedule();
                        }
                    },
                };
            },
        }),
        { dispose: () => { clearTimeout(timer); panel?.dispose(); } },
    );
}

module.exports = { registerRuntimeInspector };
