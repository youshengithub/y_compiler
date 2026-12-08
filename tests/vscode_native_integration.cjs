const assert = require("node:assert/strict");
const fs = require("node:fs");
const vscode = require("vscode");

async function until(check, description, timeout = 90000) {
    const end = Date.now() + timeout;
    while (Date.now() < end) {
        const result = await check();
        if (result) {
            return result;
        }
        await new Promise(resolve => setTimeout(resolve, 100));
    }
    throw new Error("Timed out waiting for " + description);
}

async function run() {
    const logPath = process.env.YC_VSCODE_TEST_LOG;
    const log = message => fs.appendFileSync(logPath, message + "\n");
    fs.writeFileSync(logPath, "");
    const tracked = [];
    const sessionEvents = [];
    const registry = vscode.debug.registerDebugAdapterTrackerFactory("cppvsdbg", {
        createDebugAdapterTracker(session) {
            sessionEvents.push("adapter " + session.id + " " + session.type);
            return {
                onDidSendMessage(message) {
                    if (message.event === "stopped") {
                        tracked.push({session, event: message.body});
                        log("stopped " + JSON.stringify(message.body));
                    } else if (message.type === "response" && !message.success && message.command === "launch") {
                        log("debugger launch failed " + String(message.message ?? ""));
                    }
                },
            };
        },
    });
    let breakpoints = [];
    let session;
    try {
        const folder = vscode.workspace.workspaceFolders[0];
        const extension = vscode.extensions.getExtension("ycompiler.y-language-tools");
        assert.ok(extension, "Y extension unavailable in the test window");
        const {nativeLocals} = await extension.activate();
        assert.ok(nativeLocals, "Y Locals is unavailable");
        const entry = vscode.Uri.joinPath(folder.uri, "main.y");
        const included = vscode.Uri.joinPath(folder.uri, "计数 器.y");
        await vscode.window.showTextDocument(await vscode.workspace.openTextDocument(entry));
        breakpoints = [
            new vscode.SourceBreakpoint(new vscode.Location(entry, new vscode.Position(3, 0))),
            new vscode.SourceBreakpoint(new vscode.Location(included, new vscode.Position(7, 0))),
        ];
        vscode.debug.addBreakpoints(breakpoints);
        log("starting actual Visual Studio native debugger");
        const started = await vscode.debug.startDebugging(folder, {
            name: "Y native QA fixture", type: "y-native", request: "launch",
            program: entry.fsPath, backend: "visualStudio", console: "internalConsole",
        });
        assert.equal(started, true, "debug configuration did not start");
        const first = await until(() => tracked[0], "Y source breakpoint");
        session = first.session;
        assert.equal(session.type, "cppvsdbg");
        assert.equal(first.event.reason, "breakpoint");
        const stack = stop => session.customRequest("stackTrace", {threadId: stop.event.threadId, startFrame: 0, levels: 8});
        const checkFrame = async (stop, document, line) => {
            const {stackFrames} = await stack(stop);
            const frame = stackFrames[0];
            assert.equal(vscode.Uri.file(frame.source.path).fsPath.toLowerCase(), document.fsPath.toLowerCase());
            assert.equal(frame.line, line);
        };
        await checkFrame(first, entry, 4);
        await vscode.commands.executeCommand("workbench.view.debug");

        await vscode.commands.executeCommand("y.stepIntoSource");
        const entered = await until(() => tracked[1], "Y source step into", 30000);
        await checkFrame(entered, included, 2);
        await session.customRequest("continue", {threadId: entered.event.threadId});
        const inside = await until(() => tracked[2], "the included file's breakpoint", 30000);
        assert.equal(inside.event.reason, "breakpoint");
        await checkFrame(inside, included, 8);

        const localValues = () => nativeLocals.getChildren().then(rows => Object.fromEntries(
            rows.map(row => [row.name, String(row.value)])));
        const before = await until(async () => {
            const values = await localValues();
            return values.value === "21" ? values : undefined;
        }, "Y locals before stepping", 30000);
        assert.equal(before.base, "14");
        assert.equal(before.adjustment, "7");
        assert.equal(before.word, '"甲🍐"');
        assert.equal(Number(before.ratio), 1.25);
        assert.equal(before.ready, "true");
        const sample = (await nativeLocals.getChildren()).find(row => row.name === "samples");
        assert.equal(sample.type, "int[3]");
        const elements = await nativeLocals.getChildren(sample);
        assert.deepEqual(elements.map(row => [row.name, String(row.value)]),
            [["[0]", "2"], ["[1]", "4"], ["[2]", "8"]]);
        log("included-file breakpoint: integer, text, real, bool, and array locals matched");

        await vscode.commands.executeCommand("y.runtimeInspector");
        await until(() => vscode.window.tabGroups.all.some(group =>
            group.tabs.some(tab => tab.label === "Y Runtime Inspector")), "Y Runtime Inspector panel", 30000);
        const inspection = await nativeLocals.runtimeInspection(session, {threadId: inside.event.threadId});
        assert.equal(inspection.state.mode, "native");
        assert.ok(Number.isInteger(inspection.state.frame.slot));
        const inspectedSamples = inspection.rows.find(row => row.name === "samples");
        const inspectedValue = inspection.rows.find(row => row.name === "value");
        assert.equal(inspectedValue.value, "21");
        const {memory} = nativeLocals.runtimeRow(inspectedSamples);
        assert.equal(memory.length, 3);
        assert.match(memory.nativeAddress, /^0x[0-9a-f]+$/);
        const rawSamples = await nativeLocals.runtimeWords(inspectedSamples, 0);
        assert.deepEqual(rawSamples.words.map(row => row.value), ["2", "4", "8"]);
        const locked = inspection.rows.find(row => row.name === "locked");
        assert.equal(nativeLocals.runtimeRow(locked).canEdit, false);
        await assert.rejects(nativeLocals.runtimeEdit(locked, "99"), /read-only/);
        await assert.rejects(nativeLocals.runtimeEdit(inspectedValue, "9223372036854775808"), /outside its signed 64-bit range/);
        assert.equal(await nativeLocals.runtimeEdit(inspectedValue, "22"), "22");
        log("runtime inspector: native Y slots, process address, and raw words matched");

        await vscode.commands.executeCommand("y.stepOverSource");
        const stepped = await until(() => tracked[3], "Y source step over", 30000);
        await checkFrame(stepped, included, 9);
        const after = await until(async () => {
            const values = await localValues();
            return values.value === "44" ? values : undefined;
        }, "Y locals after stepping", 30000);
        assert.equal(after.base, "14");
        log("step over: value=" + after.value);
        await vscode.commands.executeCommand("y.stepOutOfSource");
        const returned = await until(() => tracked[4], "Y source step out", 30000);
        await checkFrame(returned, entry, 5);
        const caller = await until(async () => {
            const values = await localValues();
            return values.total === "44" ? values : undefined;
        }, "caller's Y locals", 30000);
        assert.equal(caller.adjustment, undefined);
        log("step out: caller's total=" + caller.total);
    } catch (error) {
        log(sessionEvents.join("\n"));
        log("FAIL: " + (error.stack ?? String(error)));
        throw error;
    } finally {
        if (breakpoints.length) {
            vscode.debug.removeBreakpoints(breakpoints);
        }
        if (session) {
            await vscode.debug.stopDebugging(session);
        }
        registry.dispose();
    }
    log("PASS: Y Native breakpoint, source step, and Y Locals");
}

module.exports = {run};
