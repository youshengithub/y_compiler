"use strict";

const path = require("node:path");
const vscode = require("vscode");
const { contributes } = require("./package.json");

const manifestPattern = "**/yproject.toml";
const excluded = "**/{.git,.y,.venv,build,dist,node_modules,output}/**";
const diagnostic = new RegExp(contributes.problemMatchers.find(({ name }) => name === "y-compile").pattern.regexp);

function failureMessages(failures, project) {
    return failures.filter(Boolean).flatMap((failure) => failure.split(/\r?\n/).map((line) => {
        const match = diagnostic.exec(line);
        if (!match) return new vscode.TestMessage(line);
        const [, file, row, column, , detail] = match;
        const message = new vscode.TestMessage(detail);
        const uri = vscode.Uri.file(path.resolve(path.dirname(project.uri.fsPath), file));
        message.location = new vscode.Location(uri, new vscode.Position(Number(row) - 1, Number(column || 1) - 1));
        return message;
    }));
}

function createTestExplorer(compiler, execute) {
    const controller = vscode.tests.createTestController("y.projectTests", "Y Tests");
    const projects = new Map();
    const requests = new WeakMap();
    let discovered = false;
    let discovery = 0;

    async function runTool(project, command, timeout) {
        const { command: executable, args, profile } = compiler(project.uri);
        const cwd = path.dirname(project.uri.fsPath);
        const options = ["test", "--project", project.uri.fsPath];
        if (profile) {
            options.push("--build-profile", profile);
        }
        try {
            return await execute(executable, [...args, ...options, ...command], {
                cwd, windowsHide: true, timeout, maxBuffer: 2 * 1024 * 1024,
            });
        } catch (error) {
            if (error.code === 1 && error.stdout && command[0] === "--json") {
                return error;
            }
            throw error;
        }
    }

    async function discover() {
        const version = ++discovery;
        const manifests = await vscode.workspace.findFiles(manifestPattern, excluded);
        if (version !== discovery) return;
        manifests.sort((first, second) => first.fsPath.localeCompare(second.fsPath));
        const roots = [];
        const current = new Set();
        for (const uri of manifests) {
            const key = uri.toString();
            current.add(key);
            let project = projects.get(key);
            if (!project) {
                const folder = path.dirname(uri.fsPath);
                const label = vscode.workspace.asRelativePath(folder, true) || path.basename(folder);
                project = controller.createTestItem(key, label, uri);
                project.canResolveChildren = true;
                projects.set(key, project);
            }
            roots.push(project);
        }
        for (const key of projects.keys()) {
            if (!current.has(key)) projects.delete(key);
        }
        controller.items.replace(roots);
        discovered = true;
    }

    async function describe(project) {
        const request = {};
        requests.set(project, request);
        project.busy = true;
        project.error = undefined;
        try {
            const { stdout } = await runTool(project, ["--describe"], 10000);
            const entries = JSON.parse(stdout);
            if (requests.get(project) !== request) return;
            const items = entries.map(({ name, source, target }) => {
                const uri = source ? vscode.Uri.file(source) : undefined;
                const previous = project.children.get(name);
                const item = previous && previous.uri?.toString() === uri?.toString()
                    ? previous : controller.createTestItem(name, name, uri);
                item.description = target ?? undefined;
                return item;
            });
            project.children.replace(items);
        } catch (error) {
            if (requests.get(project) === request) {
                project.error = error.stderr?.trim() || error.message;
                project.children.replace([]);
            }
        } finally {
            if (requests.get(project) === request) project.busy = false;
        }
    }

    controller.resolveHandler = (project) => project ? describe(project) : discover();
    controller.refreshHandler = async () => {
        await discover();
        await Promise.all([...projects.values()].map(describe));
    };

    const runProfile = controller.createRunProfile("Run Y Test", vscode.TestRunProfileKind.Run, async (request, token) => {
        const run = controller.createTestRun(request);
        const excludedItems = new Set(request.exclude);
        try {
            if (!discovered) await discover();
            const entries = request.include ?? [...projects.values()];
            for (const entry of entries) {
                if (excludedItems.has(entry)) continue;
                const project = entry.parent ?? entry;
                if (!entry.parent && !entry.children.size) await describe(entry);
                const tests = entry.parent ? [entry] : [...entry.children].map(([, item]) => item);
                for (const test of tests) {
                    if (excludedItems.has(test)) continue;
                    if (token.isCancellationRequested) {
                        run.skipped(test);
                        continue;
                    }
                    run.started(test);
                    const start = Date.now();
                    try {
                        const { stdout, stderr } = await runTool(project, ["--json", "--exact", "--", test.label]);
                        const results = JSON.parse(stdout);
                        if (stderr) run.appendOutput(stderr.replace(/\r?\n/g, "\r\n"), undefined, test);
                        const result = results.find(({ name }) => name === test.label);
                        if (!result) throw new Error("The Y compiler returned no result for this test.");
                        const duration = Date.now() - start;
                        if (result.passed) {
                            run.passed(test, duration);
                        } else {
                            run.failed(test, failureMessages(result.failures, project), duration);
                        }
                    } catch (error) {
                        run.errored(test, new vscode.TestMessage(error.stderr?.trim() || error.message));
                    }
                }
            }
        } finally {
            run.end();
        }
    }, true);

    const manifests = vscode.workspace.createFileSystemWatcher(manifestPattern);
    return vscode.Disposable.from(controller, runProfile, manifests,
        manifests.onDidChange((uri) => {
            const project = projects.get(uri.toString());
            if (project) void describe(project);
        }),
        manifests.onDidCreate(() => { if (discovered) void discover(); }),
        manifests.onDidDelete(() => { if (discovered) void discover(); }),
        vscode.workspace.onDidChangeWorkspaceFolders(() => { if (discovered) void discover(); }),
    );
}

module.exports = { createTestExplorer };
