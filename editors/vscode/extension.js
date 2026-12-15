"use strict";

const { execFile, spawn } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { promisify } = require("node:util");
const vscode = require("vscode");
const { NativeLocals } = require("./native-locals");
const { registerRuntimeInspector } = require("./runtime-inspector");
const { createTestExplorer } = require("./test-explorer");

const selector = [{ scheme: "file", language: "y" }];
const execute = promisify(execFile);
const nativeRebuildTaskType = "y-native-rebuild";
let stopExtension;

function compiler(uri) {
    const settings = vscode.workspace.getConfiguration("y.compiler", uri);
    const command = settings.get("command", "yc");
    const baseArgs = settings.get("arguments", []);
    let args = baseArgs;
    const project = projectDirectory(uri);
    const profile = project ? settings.get("buildProfile", "") : "";
    if (project && settings.get("useProjectEnvironment", true)
            && fs.existsSync(path.join(project, ".y", "environments", "active"))) {
        args = [...args, "env", "run", "--project", project, "--"];
    }
    return { command, args, baseArgs, project, profile, key: JSON.stringify([command, args, profile, profile && project]) };
}

function projectDirectory(uri) {
    if (uri?.scheme !== "file") {
        return undefined;
    }
    const limit = vscode.workspace.getWorkspaceFolder(uri)?.uri.fsPath;
    let folder = fs.statSync(uri.fsPath, { throwIfNoEntry: false })?.isDirectory()
        ? uri.fsPath : path.dirname(uri.fsPath);
    for (;;) {
        if (fs.existsSync(path.join(folder, "yproject.toml"))) {
            return folder;
        }
        const parent = path.dirname(folder);
        if (folder === parent || folder === limit) {
            return undefined;
        }
        folder = parent;
    }
}

function range(value) {
    return new vscode.Range(value.start.line, value.start.character, value.end.line, value.end.character);
}

function protocolRange(value) {
    return {
        start: { line: value.start.line, character: value.start.character },
        end: { line: value.end.line, character: value.end.character },
    };
}

function workspaceTextEdit(value) {
    const edit = new vscode.WorkspaceEdit();
    for (const [uri, edits] of Object.entries(value?.changes ?? {})) {
        edit.set(vscode.Uri.parse(uri), edits.map((item) => vscode.TextEdit.replace(range(item.range), item.newText)));
    }
    return edit;
}

class LibraryTree {
    constructor(output) {
        this.output = output;
        this.changed = new vscode.EventEmitter();
        this.onDidChangeTreeData = this.changed.event;
        this.generation = 0;
        this.view = vscode.window.createTreeView("y.projectLibraries", { treeDataProvider: this });
    }

    refresh() {
        this.generation++;
        this.changed.fire();
    }

    dispose() {
        this.view.dispose();
        this.changed.dispose();
    }

    items(snapshot, names, parents = []) {
        return names.filter((name) => !parents.includes(name) && snapshot.libraries.has(name)).map((name) => ({
            snapshot, library: snapshot.libraries.get(name), names: [...parents, name],
        }));
    }

    getTreeItem({ snapshot, library, names }) {
        const state = library.dependencies.length
            ? vscode.TreeItemCollapsibleState.Collapsed : vscode.TreeItemCollapsibleState.None;
        const item = new vscode.TreeItem(library.name, state);
        item.id = JSON.stringify([snapshot.project, ...names]);
        item.description = library.version;
        item.tooltip = library.manifest;
        item.iconPath = new vscode.ThemeIcon("package");
        item.contextValue = "y.library";
        item.command = { command: "vscode.open", title: "Open library manifest", arguments: [vscode.Uri.file(library.manifest)] };
        return item;
    }

    async getChildren(item) {
        if (item) {
            return this.items(item.snapshot, item.library.dependencies, item.names);
        }
        const editor = vscode.window.activeTextEditor?.document.uri;
        const folder = vscode.workspace.workspaceFolders?.[0]?.uri;
        const active = projectDirectory(editor) ? editor : folder;
        const { command, args, project } = compiler(active);
        const generation = this.generation;
        if (!project) {
            this.view.message = "Open a Y project to view its libraries.";
            return [];
        }
        this.view.message = undefined;
        try {
            const { stdout } = await execute(command, [...args, "lib", "tree", "--json"], {
                cwd: project, windowsHide: true, timeout: 10000, maxBuffer: 2 * 1024 * 1024,
            });
            if (generation !== this.generation) {
                return [];
            }
            const { roots, libraries } = JSON.parse(stdout);
            const snapshot = { project, libraries: new Map(libraries.map((entry) => [entry.name, entry])) };
            const items = this.items(snapshot, roots);
            if (!items.length) {
                this.view.message = "This project has no library dependencies.";
            }
            return items;
        } catch (error) {
            if (generation === this.generation) {
                this.view.message = "Couldn't read project libraries. See the Y output channel.";
                this.output.appendLine(error.stderr?.trim() || error.message);
            }
            return [];
        }
    }
}

class Connection {
    constructor(command, args, notify, output) {
        this.notify = notify;
        this.output = output;
        this.buffer = Buffer.alloc(0);
        this.nextId = 1;
        this.pending = new Map();
        this.documents = new Map();
        this.closed = false;
        this.child = spawn(command, [...args, "lsp"], { windowsHide: true });
        this.child.stdout.on("data", (chunk) => {
            try {
                this.receive(chunk);
            } catch (error) {
                this.fail(error);
                this.child.kill();
            }
        });
        this.child.stderr.on("data", (chunk) => output.append(chunk.toString("utf8")));
        this.child.stdin.on("error", (error) => this.fail(error));
        this.child.on("error", (error) => this.fail(error));
        this.child.on("exit", (code, signal) => this.fail(new Error(`Language server exited (${code ?? signal})`)));
    }

    fail(error) {
        if (this.closed) {
            return;
        }
        this.closed = true;
        if (!this.stopping) {
            this.output.appendLine(error.message);
        }
        for (const request of this.pending.values()) {
            request.reject(error);
        }
        this.pending.clear();
    }

    send(message) {
        if (this.closed) {
            throw new Error("Y language server is unavailable");
        }
        const payload = Buffer.from(JSON.stringify({ jsonrpc: "2.0", ...message }), "utf8");
        this.child.stdin.write(Buffer.concat([Buffer.from(`Content-Length: ${payload.length}\r\n\r\n`), payload]));
    }

    request(method, params) {
        return new Promise((resolve, reject) => {
            const id = this.nextId++;
            this.pending.set(id, { resolve, reject });
            try {
                this.send({ id, method, params });
            } catch (error) {
                this.pending.delete(id);
                reject(error);
            }
        });
    }

    receive(chunk) {
        this.buffer = Buffer.concat([this.buffer, chunk]);
        for (;;) {
            const separator = this.buffer.indexOf("\r\n\r\n");
            if (separator < 0) {
                if (this.buffer.length > 8192) {
                    throw new Error("Invalid Y language server header");
                }
                return;
            }
            const header = this.buffer.subarray(0, separator).toString("ascii");
            const match = /^Content-Length:\s*(\d+)\s*$/im.exec(header);
            const length = match ? Number(match[1]) : 0;
            if (!length || length > 16 * 1024 * 1024) {
                throw new Error("Invalid Y language server message length");
            }
            const start = separator + 4;
            if (this.buffer.length < start + length) {
                return;
            }
            const message = JSON.parse(this.buffer.subarray(start, start + length).toString("utf8"));
            this.buffer = this.buffer.subarray(start + length);
            const request = this.pending.get(message.id);
            if (request) {
                this.pending.delete(message.id);
                if (message.error) {
                    request.reject(new Error(message.error.message));
                } else {
                    request.resolve(message.result);
                }
            } else if (message.method) {
                this.notify(message.method, message.params);
            }
        }
    }

    sync(document, edit) {
        const uri = document.uri.toString();
        const previous = this.documents.get(uri);
        const version = document.version;
        if (previous === undefined) {
            this.send({ method: "textDocument/didOpen", params: {
                textDocument: { uri, languageId: "y", version, text: document.getText() },
            } });
        } else if (previous !== version) {
            const change = this.incremental && edit?.version === version && previous + 1 === version
                ? edit.change : { text: document.getText() };
            this.send({ method: "textDocument/didChange", params: {
                textDocument: { uri, version },
                contentChanges: [change],
            } });
        }
        this.documents.set(uri, version);
    }

    async dispose() {
        this.stopping = true;
        if (this.closed) {
            return;
        }
        let timer;
        try {
            await Promise.race([this.request("shutdown"), new Promise((_, reject) => {
                timer = setTimeout(() => reject(new Error("Y language server shutdown timed out")), 1000);
            })]);
            this.send({ method: "exit" });
            this.child.stdin.end();
        } catch {
            this.child.kill();
        } finally {
            clearTimeout(timer);
        }
    }
}

function activate(context) {
    const output = vscode.window.createOutputChannel("Y");
    const diagnostics = vscode.languages.createDiagnosticCollection("y");
    const hintsChanged = new vscode.EventEmitter();
    const connections = new Map();
    const nativePrograms = new Map();
    const nativeSessions = new Map();
    const nativeLocals = new NativeLocals(context.subscriptions, program => nativePrograms.get(program)?.metadata, output);
    registerRuntimeInspector(context, nativeLocals);
    let restartPending;
    let stopped = false;

    function notification(key, method, params) {
        if (method === "textDocument/publishDiagnostics") {
            const uri = vscode.Uri.parse(params.uri);
            const document = vscode.workspace.textDocuments.find((item) => item.uri.toString() === uri.toString());
            if (document && (key !== compiler(document.uri).key
                    || params.version !== undefined && params.version !== document.version)) {
                return;
            }
            diagnostics.set(uri, params.diagnostics.map((entry) => {
                const diagnostic = new vscode.Diagnostic(range(entry.range), entry.message, (entry.severity ?? 1) - 1);
                diagnostic.source = entry.source || "yc";
                if (entry.relatedInformation) {
                    diagnostic.relatedInformation = entry.relatedInformation.map((related) =>
                        new vscode.DiagnosticRelatedInformation(
                            new vscode.Location(vscode.Uri.parse(related.location.uri), range(related.location.range)),
                            related.message,
                        ));
                }
                return diagnostic;
            }));
            hintsChanged.fire();
        } else if (method === "window/logMessage") {
            output.appendLine(params.message);
        }
    }

    function isY(document) {
        return document.languageId === "y" && document.uri.scheme === "file";
    }

    function start(uri) {
        const { command, args, key, project, profile } = compiler(uri);
        let connection = connections.get(key);
        if (!connection || connection.client.closed) {
            const client = new Connection(command, args, (method, params) => {
                if (connections.get(key)?.client === client) {
                    notification(key, method, params);
                }
            }, output);
            const folder = vscode.workspace.getWorkspaceFolder(uri);
            const ready = client.request("initialize", {
                processId: process.pid,
                rootUri: folder?.uri.toString() ?? null,
                workspaceFolders: vscode.workspace.workspaceFolders?.map((entry) => ({
                    name: entry.name,
                    uri: entry.uri.toString(),
                })) ?? null,
                initializationOptions: profile ? { buildProfile: profile, projectUri: vscode.Uri.file(project).toString() } : {},
                capabilities: {
                    general: { positionEncodings: ["utf-16"] },
                    textDocument: {
                        publishDiagnostics: { relatedInformation: true },
                        documentSymbol: { hierarchicalDocumentSymbolSupport: true },
                    },
                },
            }).then((initialized) => {
                const syncKind = initialized?.capabilities?.textDocumentSync;
                client.incremental = (syncKind?.change ?? syncKind) === 2;
                client.send({ method: "initialized", params: {} });
                for (const document of vscode.workspace.textDocuments.filter(isY)) {
                    client.sync(document);
                }
                return client;
            });
            connection = { client, ready };
            connections.set(key, connection);
        }
        return connection.ready;
    }

    async function query(document, position, method, additional = {}, reportError = false) {
        try {
            const client = await start(document.uri);
            client.sync(document);
            const params = { textDocument: { uri: document.uri.toString() }, ...additional };
            if (position) {
                params.position = { line: position.line, character: position.character };
            }
            return await client.request(method, params);
        } catch (error) {
            if (reportError) {
                throw error;
            }
            output.appendLine(error.message);
            return undefined;
        }
    }

    async function sync(document, edit) {
        if (!stopped && isY(document)) {
            try {
                await start(document.uri);
                await Promise.allSettled(Array.from(connections.values(), ({ ready }) =>
                    ready.then((client) => { if (!client.closed) client.sync(document, edit); })));
            } catch (error) {
                output.appendLine(error.message);
            }
        }
    }

    function closeConnections() {
        const closing = Array.from(connections.values(), ({ client }) => client.dispose());
        connections.clear();
        return Promise.allSettled(closing);
    }

    function restart() {
        if (!restartPending) {
            diagnostics.clear();
            restartPending = closeConnections().then(() => {
                restartPending = undefined;
                for (const document of vscode.workspace.textDocuments.filter(isY)) {
                    void sync(document);
                }
            });
        }
        return restartPending;
    }

    function task(label, args, active = vscode.window.activeTextEditor?.document.uri) {
        const folder = active ? vscode.workspace.getWorkspaceFolder(active) : vscode.workspace.workspaceFolders?.[0];
        const execution = compiler(active ?? folder?.uri);
        const cwd = execution.project ?? folder?.uri.fsPath
            ?? (active?.scheme === "file" ? path.dirname(active.fsPath) : undefined);
        const profile = execution.profile && ["doctor", "run", "test"].includes(args[0])
            ? ["--build-profile", execution.profile] : [];
        const watching = args.includes("--watch");
        const matcher = watching ? "$y-watch" : ["run", "test"].includes(args[0]) ? "$y-compile" : undefined;
        const compilerArgs = ["env", "sync"].includes(args[0]) ? execution.baseArgs : execution.args;
        const command = new vscode.Task(
            { type: "y", command: args[0] }, folder || vscode.TaskScope.Global, label, "Y",
            new vscode.ProcessExecution(execution.command, [...compilerArgs, ...args, ...profile], { cwd }),
            matcher,
        );
        command.isBackground = watching;
        return vscode.tasks.executeTask(command);
    }

    async function runProject() {
        const document = vscode.window.activeTextEditor?.document;
        const uri = document?.uri ?? vscode.workspace.workspaceFolders?.[0]?.uri;
        const project = projectDirectory(uri);
        if (!project && (!document || !isY(document))) {
            vscode.window.showInformationMessage("Open a Y project or source file to run it.");
            return;
        }
        if (document?.isDirty && isY(document) && !await document.save()) {
            return;
        }
        return task("Run Y Project", project ? ["run"] : ["run", uri.fsPath]);
    }

    async function openCompilerLab(record) {
        const document = vscode.window.activeTextEditor?.document;
        if (!document || !isY(document)) {
            vscode.window.showInformationMessage("Open a saved Y source file to inspect its compilation.");
            return;
        }
        if (document.isDirty && !await document.save()) return;
        const { command, args, profile, project } = compiler(document.uri);
        const source = document.uri.fsPath;
        let directory;
        try {
            directory = await fs.promises.mkdtemp(path.join(os.tmpdir(), "yc-lesson-"));
            const report = path.join(directory, "lesson.html");
            const flags = [...args, "learn", source, "-o", report];
            if (profile) flags.push("--build-profile", profile);
            if (record) flags.push("--run");
            try {
                await execute(command, flags, { cwd: project ?? path.dirname(source), windowsHide: true });
            } catch (error) {
                // Syntax and VM errors still produce an inspectable partial report.
                if (error.code !== 1 || !fs.existsSync(report)) throw error;
            }
            const html = await fs.promises.readFile(report, "utf8");
            const panel = vscode.window.createWebviewPanel("y.compilerLab", "Y · " + path.basename(source),
                vscode.ViewColumn.Beside, { enableScripts: true, localResourceRoots: [] });
            panel.webview.html = html;
        } catch (error) {
            output.appendLine(error.message);
            vscode.window.showErrorMessage("Y Compiler Lab: " + (error.stderr || error.message).trim().slice(0, 500));
        } finally {
            if (directory) await fs.promises.rm(directory, { recursive: true, force: true });
        }
    }

    async function selectEnvironment() {
        const active = vscode.window.activeTextEditor?.document.uri ?? vscode.workspace.workspaceFolders?.[0]?.uri;
        const { command, baseArgs, project } = compiler(active);
        if (!project) {
            vscode.window.showInformationMessage("Open a Y project to select its environment.");
            return;
        }
        const options = { cwd: project, windowsHide: true };
        try {
            const { stdout } = await execute(command, [...baseArgs, "env", "list", "--json", "--project", project], options);
            const installed = JSON.parse(stdout);
            if (!installed.length) {
                vscode.window.showInformationMessage("Create a project environment with yc env create or yc env sync.");
                return;
            }
            const choices = installed.map((entry) => ({
                label: entry.name,
                description: `Y ${entry.y} · ${entry.python}${entry.active ? " · Current" : ""}`,
                active: entry.active,
            }));
            const usingConfigured = !installed.some((entry) => entry.active);
            choices.push({ label: "Use configured compiler", description: usingConfigured ? "Current" : undefined,
                active: usingConfigured, configured: true });
            const selection = await vscode.window.showQuickPick(choices, { placeHolder: "Select a Y environment for this project" });
            if (selection && !selection.active) {
                const choice = selection.configured ? "--default" : selection.label;
                await execute(command, [...baseArgs, "env", "use", choice, "--project", project], options);
                await restart();
            }
        } catch (error) {
            output.appendLine(error.stderr?.trim() || error.message);
            vscode.window.showErrorMessage("Couldn't select the Y environment. See the Y output channel.");
        }
    }

    async function restoreProjectFiles(kind) {
        const uri = vscode.window.activeTextEditor?.document.uri ?? vscode.workspace.workspaceFolders?.[0]?.uri;
        const project = projectDirectory(uri);
        if (!project) {
            vscode.window.showInformationMessage("Open a Y project to restore its locked dependencies.");
            return;
        }
        if (kind === "project") {
            return task("Restore Locked Project", ["sync"]);
        }
        if (kind === "registry") {
            return task("Restore Locked Libraries from Registry", ["lib", "sync"]);
        }
        const directory = ["wheelDirectory", "projectDirectory"].includes(kind);
        const bundles = kind === "bundles";
        const filters = {
            bundles: { "Y library bundle": ["ylib"] },
            wheel: { "Y compiler wheel": ["whl"] },
        };
        const files = await vscode.window.showOpenDialog({
            defaultUri: vscode.Uri.file(project),
            canSelectFiles: !directory,
            canSelectFolders: directory,
            canSelectMany: bundles,
            filters: filters[kind],
            openLabel: "Restore",
        });
        if (!files?.length) {
            return;
        }
        if (kind === "projectDirectory") {
            return task("Restore Locked Project", ["sync", "--from-directory", files[0].fsPath]);
        }
        if (bundles) {
            return task("Restore Locked Libraries", ["lib", "sync", ...files.flatMap((file) => ["--bundle", file.fsPath])]);
        }
        return task("Restore Locked Environment", ["env", "sync", directory ? "--wheel-dir" : "--wheel", files[0].fsPath]);
    }

    function outline(value) {
        const symbol = new vscode.DocumentSymbol(value.name, value.detail, value.kind - 1,
            range(value.range), range(value.selectionRange));
        symbol.children = (value.children ?? []).map(outline);
        return symbol;
    }

    async function removeNativeProgram(program) {
        const entry = nativePrograms.get(program);
        if (!entry) {
            return;
        }
        const { directory } = entry;
        clearTimeout(entry.cleanup);
        nativePrograms.delete(program);
        try {
            if (await fs.promises.realpath(directory) === directory) {
                await fs.promises.rm(directory, { recursive: true, force: true, maxRetries: 3 });
            }
        } catch (error) {
            if (error.code !== "ENOENT") {
                output.appendLine(error.message);
            }
        }
    }

    async function buildNativeProgram(program, entry, signal) {
        const { cwd, source, configuration, directory, useVisualStudio } = entry;
        const tool = compiler(vscode.Uri.file(source));
        const args = [...tool.args, source, "--target", "native", "--native-debug", "-O0", "-o", program];
        if (tool.project) {
            args.push("--project", tool.project);
        }
        const profile = configuration.buildProfile ?? tool.profile;
        if (profile) {
            args.push("--build-profile", profile);
        }
        const options = { cwd, windowsHide: true, maxBuffer: 2 * 1024 * 1024, signal };
        if (!useVisualStudio) {
            await execute(tool.command, args, options);
            return;
        }
        const metadata = path.join(directory, "locals.json");
        try {
            await execute(tool.command, [...args, "--native-debug-metadata", metadata], options);
            entry.metadata = JSON.parse(await fs.promises.readFile(metadata, "utf8"));
        } catch (error) {
            if (!error.stderr?.includes("unrecognized arguments: --native-debug-metadata")) {
                throw error;
            }
            entry.metadata = undefined;
            output.appendLine("The selected yc is too old for Y Locals. Source breakpoints are still available.");
            await execute(tool.command, args, options);
        }
        if (!fs.existsSync(program + ".pdb")) {
            throw new Error("The native build produced no PDB. Set the project's native compiler to MSVC cl.");
        }
    }

    function nativeRebuildTask(program, entry) {
        const execution = new vscode.CustomExecution(async () => {
            const write = new vscode.EventEmitter();
            const close = new vscode.EventEmitter();
            const controller = new AbortController();
            return {
                onDidWrite: write.event,
                onDidClose: close.event,
                async open() {
                    try {
                        await buildNativeProgram(program, entry, controller.signal);
                        close.fire(0);
                    } catch (error) {
                        if (!controller.signal.aborted) {
                            const message = error.stderr?.trim() || error.message;
                            output.appendLine(message);
                            write.fire(message.replace(/\r?\n/g, "\r\n") + "\r\n");
                        }
                        close.fire(1);
                    } finally {
                        write.dispose();
                        close.dispose();
                    }
                },
                close() { controller.abort(); },
            };
        });
        const task = new vscode.Task(entry.rebuildTask, entry.folder, "Rebuild Y native program", "Y", execution);
        task.presentationOptions = { reveal: vscode.TaskRevealKind.Silent, panel: vscode.TaskPanelKind.Dedicated };
        return task;
    }

    async function prepareNativeDebug(folder, configuration, token) {
        const { backend, debugger: lldb, disableASLR, stopOnEntry, ...launch } = configuration;
        const useVisualStudio = backend === "visualStudio";
        if (token?.isCancellationRequested) {
            return undefined;
        }
        if (backend !== undefined && backend !== "lldb" && !useVisualStudio) {
            vscode.window.showErrorMessage("Choose lldb or visualStudio for the Y native debugger backend.");
            return undefined;
        }
        if (useVisualStudio && process.platform !== "win32") {
            vscode.window.showErrorMessage("The Visual Studio Windows Debugger requires Windows. Choose the LLDB backend on this system.");
            return undefined;
        }
        const windowsDebugger = useVisualStudio ? vscode.extensions.getExtension("ms-vscode.cpptools") : undefined;
        if (useVisualStudio && !windowsDebugger) {
            vscode.window.showErrorMessage("Install the C/C++ extension to use the Visual Studio Windows Debugger.");
            return undefined;
        }
        const input = configuration.ySource ?? configuration.program ?? vscode.window.activeTextEditor?.document.uri.fsPath;
        if (!input) {
            vscode.window.showErrorMessage("Choose a Y source file for native debugging.");
            return undefined;
        }
        const base = folder?.uri.fsPath ?? process.cwd();
        const requestedCwd = configuration.cwd ? path.resolve(base, configuration.cwd) : undefined;
        const source = path.resolve(requestedCwd ?? base, input);
        const tool = compiler(vscode.Uri.file(source));
        const cwd = requestedCwd ?? tool.project ?? path.dirname(source);
        const debuggerCommand = useVisualStudio ? undefined : lldb ?? process.env.Y_LLDB_DAP ?? "lldb-dap";
        let program;
        try {
            const document = vscode.workspace.textDocuments.find(item => item.uri.scheme === "file"
                && path.relative(source, item.uri.fsPath) === "");
            if (document?.isDirty && !await document.save()) {
                return undefined;
            }
            await windowsDebugger?.activate();
            if (debuggerCommand) {
                await execute(debuggerCommand, ["--help"], { cwd, windowsHide: true, timeout: 5000 });
            }
            if (token?.isCancellationRequested) {
                return undefined;
            }
            const temporary = await fs.promises.realpath(os.tmpdir());
            const directory = await fs.promises.mkdtemp(path.join(temporary, "yc-native-debug-"));
            program = path.join(directory, process.platform === "win32" ? "program.exe" : "program");
            const rebuildTask = useVisualStudio && folder && !launch.postRestartTask
                ? { type: nativeRebuildTaskType, program } : undefined;
            const entry = { directory, cwd, source, useVisualStudio, configuration, folder, rebuildTask };
            nativePrograms.set(program, entry);
            await buildNativeProgram(program, entry);
            if (token?.isCancellationRequested) {
                await removeNativeProgram(program);
                return undefined;
            }
            const prepared = { ...launch, cwd, program, ySource: source };
            if (useVisualStudio) {
                return { ...prepared, type: "cppvsdbg", console: configuration.console ?? "integratedTerminal",
                    requireExactSource: false, stopAtEntry: stopOnEntry ?? false,
                    postRestartTask: launch.postRestartTask ?? rebuildTask };
            }
            return { ...prepared, debugger: debuggerCommand, disableASLR: disableASLR ?? false, stopOnEntry };
        } catch (error) {
            await removeNativeProgram(program);
            if (!token?.isCancellationRequested) {
                output.appendLine(error.stderr?.trim() || error.message);
                vscode.window.showErrorMessage("Couldn't start native Y debugging. See the Y output channel.");
            }
            return undefined;
        }
    }

    async function debugWithVisualStudio() {
        const document = vscode.window.activeTextEditor?.document;
        if (process.platform !== "win32" || !document || !isY(document)) {
            return;
        }
        const folder = vscode.workspace.getWorkspaceFolder(document.uri);
        const result = await prepareNativeDebug(folder, { name: "Y Native (Visual Studio)", type: "y-native",
            request: "launch", program: document.uri.fsPath, backend: "visualStudio" });
        if (!result) {
            return;
        }
        let started = false;
        try {
            started = await vscode.debug.startDebugging(folder, result);
        } catch (error) {
            output.appendLine(error.message);
            vscode.window.showErrorMessage("Couldn't start the Visual Studio Windows Debugger. See the Y output channel.");
        } finally {
            if (!started) {
                await removeNativeProgram(result.program);
            }
        }
    }

    const libraries = new LibraryTree(output);
    const environment = vscode.workspace.createFileSystemWatcher("**/.y/environments/active");
    const projects = vscode.workspace.createFileSystemWatcher("**/yproject.toml");
    const libraryLocks = vscode.workspace.createFileSystemWatcher("**/y.lock.json");
    const sources = vscode.workspace.createFileSystemWatcher("**/*.y");
    function watchedFileChanged(uri, type) {
        for (const { client } of connections.values()) {
            client.send({ method: "workspace/didChangeWatchedFiles", params: { changes: [{ uri: uri.toString(), type }] } });
        }
    }
    function projectChanged(uri, type) {
        watchedFileChanged(uri, type);
        libraries.refresh();
        if (type !== 2) {
            void restart();
        }
    }
    function compilerChanged() {
        libraries.refresh();
        return restart();
    }
    const refreshLibraries = () => libraries.refresh();
    context.subscriptions.push(
        output,
        diagnostics,
        hintsChanged,
        libraries,
        createTestExplorer(compiler, execute),
        environment,
        environment.onDidCreate(compilerChanged),
        environment.onDidChange(compilerChanged),
        environment.onDidDelete(compilerChanged),
        projects,
        projects.onDidCreate((uri) => projectChanged(uri, 1)),
        projects.onDidChange((uri) => projectChanged(uri, 2)),
        projects.onDidDelete((uri) => projectChanged(uri, 3)),
        libraryLocks,
        libraryLocks.onDidCreate(refreshLibraries),
        libraryLocks.onDidChange(refreshLibraries),
        libraryLocks.onDidDelete(refreshLibraries),
        sources,
        sources.onDidCreate((uri) => watchedFileChanged(uri, 1)),
        sources.onDidChange((uri) => watchedFileChanged(uri, 2)),
        sources.onDidDelete((uri) => watchedFileChanged(uri, 3)),
        vscode.workspace.onDidChangeWorkspaceFolders(compilerChanged),
        vscode.window.onDidChangeActiveTextEditor(refreshLibraries),
        vscode.tasks.onDidEndTaskProcess(({ execution }) => {
            const { type, command } = execution.task.definition;
            if (type === "y" && command === "sync") {
                void compilerChanged();
            } else if (type === "y" && ["env", "lib"].includes(command)) {
                libraries.refresh();
            }
        }),
        vscode.workspace.onDidOpenTextDocument(sync),
        vscode.workspace.onDidChangeTextDocument(({ document, contentChanges }) => {
            const change = contentChanges.length === 1 ? contentChanges[0] : undefined;
            const edit = change && { version: document.version,
                change: { range: protocolRange(change.range), rangeLength: change.rangeLength, text: change.text } };
            return sync(document, edit);
        }),
        vscode.workspace.onDidCloseTextDocument((document) => {
            const uri = document.uri.toString();
            for (const { client } of connections.values()) {
                if (!client.closed && client.documents.delete(uri)) {
                    client.send({ method: "textDocument/didClose", params: { textDocument: { uri } } });
                }
            }
        }),
        vscode.workspace.onDidChangeConfiguration((event) => {
            if (event.affectsConfiguration("y.compiler")) {
                return compilerChanged();
            }
        }),
        vscode.languages.registerCompletionItemProvider(selector, {
            async provideCompletionItems(document, position) {
                const result = await query(document, position, "textDocument/completion");
                return new vscode.CompletionList((result?.items ?? []).map((value) => {
                    const item = new vscode.CompletionItem(value.label, value.kind - 1);
                    item.detail = value.detail;
                    item.filterText = value.filterText;
                    item.sortText = value.sortText;
                    if (value.textEdit) {
                        item.range = range(value.textEdit.range);
                        item.insertText = value.textEdit.newText;
                    }
                    return item;
                }), result?.isIncomplete ?? false);
            },
        }, ".", ":", '"', "<", "/"),
        vscode.languages.registerHoverProvider(selector, {
            async provideHover(document, position) {
                const result = await query(document, position, "textDocument/hover");
                return result?.contents ? new vscode.Hover(result.contents.value) : undefined;
            },
        }),
        vscode.languages.registerSignatureHelpProvider(selector, {
            async provideSignatureHelp(document, position) {
                const result = await query(document, position, "textDocument/signatureHelp");
                if (!result) {
                    return undefined;
                }
                const help = new vscode.SignatureHelp();
                help.signatures = result.signatures.map((value) => {
                    const signature = new vscode.SignatureInformation(value.label);
                    signature.parameters = value.parameters.map((argument) => new vscode.ParameterInformation(argument.label));
                    return signature;
                });
                help.activeSignature = result.activeSignature;
                help.activeParameter = result.activeParameter;
                return help;
            },
        }, "(", ","),
        vscode.languages.registerDefinitionProvider(selector, {
            async provideDefinition(document, position) {
                const result = await query(document, position, "textDocument/definition");
                return result?.uri ? new vscode.Location(vscode.Uri.parse(result.uri), range(result.range)) : undefined;
            },
        }),
        vscode.languages.registerReferenceProvider(selector, {
            async provideReferences(document, position, context) {
                const result = await query(document, position, "textDocument/references", {
                    context: { includeDeclaration: context.includeDeclaration },
                });
                return (result ?? []).map((value) => new vscode.Location(vscode.Uri.parse(value.uri), range(value.range)));
            },
        }),
        vscode.languages.registerDocumentHighlightProvider(selector, {
            async provideDocumentHighlights(document, position) {
                const result = await query(document, position, "textDocument/documentHighlight");
                return (result ?? []).map((value) => new vscode.DocumentHighlight(range(value.range), value.kind - 1));
            },
        }),
        vscode.languages.registerRenameProvider(selector, {
            async prepareRename(document, position) {
                const result = await query(document, position, "textDocument/prepareRename");
                return result ? { range: range(result.range), placeholder: result.placeholder } : undefined;
            },
            async provideRenameEdits(document, position, newName) {
                const version = document.version;
                const versions = new Map(vscode.workspace.textDocuments.map(item => [item.uri.toString(), item.version]));
                const result = await query(document, position, "textDocument/rename", { newName }, true);
                if (document.version !== version) {
                    throw new Error("The document changed while checking the rename. Try again.");
                }
                for (const uri of Object.keys(result?.changes ?? {})) {
                    const target = vscode.Uri.parse(uri);
                    const open = vscode.workspace.textDocuments.find(item => item.uri.toString() === target.toString());
                    if (open && (versions.has(open.uri.toString())
                        ? versions.get(open.uri.toString()) !== open.version : open.isDirty)) {
                        throw new Error("A file changed while checking the rename. Try again.");
                    }
                }
                return workspaceTextEdit(result);
            },
        }),
        vscode.languages.registerCodeActionsProvider(selector, {
            async provideCodeActions(document, selection, context) {
                const relevant = context.diagnostics.filter(item => item.source === "yc" &&
                    item.severity === vscode.DiagnosticSeverity.Error && !item.relatedInformation?.length);
                if (!relevant.length) {
                    return [];
                }
                const version = document.version;
                const result = await query(document, undefined, "textDocument/codeAction", {
                    range: protocolRange(selection),
                    context: { diagnostics: relevant.map(item => ({
                        range: protocolRange(item.range), message: item.message, severity: 1, source: item.source,
                    })), only: context.only ? [context.only.value] : undefined },
                });
                if (document.version !== version) {
                    return [];
                }
                return (result ?? []).map(item => {
                    const action = new vscode.CodeAction(item.title, vscode.CodeActionKind.QuickFix);
                    action.diagnostics = relevant;
                    action.isPreferred = item.isPreferred;
                    action.edit = workspaceTextEdit(item.edit);
                    return action;
                });
            },
        }, { providedCodeActionKinds: [vscode.CodeActionKind.QuickFix] }),
        vscode.languages.registerInlayHintsProvider(selector, {
            onDidChangeInlayHints: hintsChanged.event,
            async provideInlayHints(document, requestedRange) {
                const { start, end } = requestedRange;
                const result = await query(document, undefined, "textDocument/inlayHint", {
                    range: { start: { line: start.line, character: start.character },
                        end: { line: end.line, character: end.character } },
                });
                return (result ?? []).map(({ position, label, kind }) => new vscode.InlayHint(
                    new vscode.Position(position.line, position.character), label, kind));
            },
        }),
        vscode.languages.registerDocumentSymbolProvider(selector, {
            async provideDocumentSymbols(document) {
                const result = await query(document, undefined, "textDocument/documentSymbol");
                return (result ?? []).map(outline);
            },
        }),
        vscode.languages.registerDocumentFormattingEditProvider(selector, {
            async provideDocumentFormattingEdits(document, options) {
                const result = await query(document, undefined, "textDocument/formatting", { options });
                return (result ?? []).map((value) => vscode.TextEdit.replace(range(value.range), value.newText));
            },
        }),
        vscode.languages.registerWorkspaceSymbolProvider({
            async provideWorkspaceSymbols(search) {
                const uri = vscode.window.activeTextEditor?.document.uri ?? vscode.workspace.workspaceFolders?.[0]?.uri;
                if (uri?.scheme !== "file") {
                    return [];
                }
                try {
                    const result = await (await start(uri)).request("workspace/symbol", { query: search });
                    return result.map((value) => new vscode.SymbolInformation(value.name, value.kind - 1,
                        value.containerName, new vscode.Location(vscode.Uri.parse(value.location.uri),
                            range(value.location.range))));
                } catch (error) {
                    output.appendLine(error.message);
                    return [];
                }
            },
        }),
        vscode.debug.registerDebugAdapterDescriptorFactory("y", {
            createDebugAdapterDescriptor(session) {
                const program = session.configuration?.program;
                const uri = typeof program === "string" && path.isAbsolute(program) ? vscode.Uri.file(program)
                    : session.workspaceFolder?.uri ?? vscode.window.activeTextEditor?.document.uri;
                const { command, args } = compiler(uri);
                return new vscode.DebugAdapterExecutable(command, [...args, "debug-adapter"]);
            },
        }),
        vscode.debug.registerDebugConfigurationProvider("y", {
            resolveDebugConfigurationWithSubstitutedVariables(folder, configuration) {
                const source = configuration.program;
                const uri = typeof source === "string" && path.isAbsolute(source) ? vscode.Uri.file(source) : folder?.uri;
                const { profile } = compiler(uri);
                return { ...configuration, buildProfile: configuration.buildProfile ?? (profile || undefined) };
            },
        }),
        vscode.debug.registerDebugConfigurationProvider("y-native", {
            resolveDebugConfigurationWithSubstitutedVariables(folder, configuration, token) {
                return prepareNativeDebug(folder, configuration, token);
            },
        }),
        vscode.debug.registerDebugAdapterDescriptorFactory("y-native", {
            createDebugAdapterDescriptor(session) {
                return new vscode.DebugAdapterExecutable(session.configuration.debugger ?? "lldb-dap", []);
            },
        }),
        vscode.tasks.registerTaskProvider(nativeRebuildTaskType, {
            provideTasks() {
                return Array.from(nativePrograms, ([program, entry]) =>
                    entry.rebuildTask && nativeRebuildTask(program, entry)).filter(Boolean);
            },
            resolveTask(task) {
                const program = task.definition.program;
                const entry = nativePrograms.get(program);
                return entry?.rebuildTask ? nativeRebuildTask(program, entry) : undefined;
            },
        }),
        vscode.debug.registerDebugAdapterTrackerFactory("*", {
            createDebugAdapterTracker(session) {
                const program = session.configuration.program;
                const entry = nativePrograms.get(program);
                if (!entry) {
                    return undefined;
                }
                clearTimeout(entry.cleanup);
                const run = { program, restarting: false };
                nativeSessions.set(session.id, run);
                return {
                    onWillReceiveMessage(message) {
                        if ((message.command === "terminate" || message.command === "disconnect") && message.arguments?.restart) {
                            run.restarting = true;
                        }
                    },
                };
            },
        }),
        vscode.debug.onDidTerminateDebugSession((session) => {
            const run = nativeSessions.get(session.id);
            if (!run) {
                void removeNativeProgram(session.configuration.program);
                return;
            }
            nativeSessions.delete(session.id);
            const entry = nativePrograms.get(run.program);
            if (entry && run.restarting) {
                entry.cleanup = setTimeout(() => void removeNativeProgram(run.program), 10 * 60 * 1000);
                entry.cleanup.unref();
            } else {
                void removeNativeProgram(run.program);
            }
        }),
        vscode.commands.registerCommand("y.debugWithVisualStudio", debugWithVisualStudio),
        vscode.commands.registerCommand("y.stepOverSource", () => nativeLocals.stepSource("stepOver")),
        vscode.commands.registerCommand("y.stepIntoSource", () => nativeLocals.stepSource("stepInto")),
        vscode.commands.registerCommand("y.stepOutOfSource", () => nativeLocals.stepSource("stepOut")),
        vscode.commands.registerCommand("y.compilerLab", () => openCompilerLab(false)),
        vscode.commands.registerCommand("y.compilerLabReplay", () => openCompilerLab(true)),
        vscode.commands.registerCommand("y.runProject", runProject),
        vscode.commands.registerCommand("y.checkEnvironment", () => task("Check Native Toolchain", ["doctor", "--check-native"])),
        vscode.commands.registerCommand("y.checkLocks", () => task("Check Project Locks", ["doctor", "--check-locks"])),
        vscode.commands.registerCommand("y.selectEnvironment", selectEnvironment),
        vscode.commands.registerCommand("y.showLibraries", () => task("Show Project Libraries", ["lib", "tree"])),
        vscode.commands.registerCommand("y.explainLibrary", (item) => {
            if (item?.library?.name && item?.snapshot?.project) {
                return task("Explain Library Dependency", ["lib", "why", item.library.name], vscode.Uri.file(item.snapshot.project));
            }
        }),
        vscode.commands.registerCommand("y.checkLibraryUpdates", () => task("Check Library Updates", ["lib", "outdated"])),
        vscode.commands.registerCommand("y.refreshLibraries", refreshLibraries),
        vscode.commands.registerCommand("y.restoreEnvironment", () => restoreProjectFiles("wheel")),
        vscode.commands.registerCommand("y.restoreEnvironmentFromDirectory", () => restoreProjectFiles("wheelDirectory")),
        vscode.commands.registerCommand("y.restoreProject", () => restoreProjectFiles("project")),
        vscode.commands.registerCommand("y.restoreProjectFromDirectory", () => restoreProjectFiles("projectDirectory")),
        vscode.commands.registerCommand("y.restoreLibraries", () => restoreProjectFiles("bundles")),
        vscode.commands.registerCommand("y.restoreLibrariesFromRegistry", () => restoreProjectFiles("registry")),
        vscode.commands.registerCommand("y.runTests", () => task("Run Project Tests", ["test"])),
        vscode.commands.registerCommand("y.watchTests", () => task("Watch Project Tests", ["test", "--watch"])),
    );

    for (const document of vscode.workspace.textDocuments.filter(isY)) {
        void sync(document);
    }
    stopExtension = () => {
        stopped = true;
        return Promise.allSettled([closeConnections(), ...Array.from(nativePrograms.keys(), removeNativeProgram)]);
    };
    return { nativeLocals };
}

function deactivate() {
    return stopExtension?.();
}

module.exports = { activate, deactivate };
