"use strict";

const path = require("node:path");
const vscode = require("vscode");

const viewId = "y.nativeLocals";
const arrayPageSize = 100;
const textPreviewCharacters = 256;
const sourceStepModes = {stepOver: 1n, stepInto: 2n, stepOut: 3n};
const resumeCommands = new Set(["continue", "next", "stepIn", "stepOut", "stepBack", "reverseContinue",
    "restart", "restartFrame", "goto", "terminate", "disconnect"]);

function sourceKey(source, line) {
    return path.normalize(source).toLowerCase() + ":" + line;
}

function indexLocations(locations) {
    const index = new Map();
    for (const [instruction, source, line] of locations) {
        const key = sourceKey(source, line);
        if (!index.has(key)) {
            index.set(key, []);
        }
        index.get(key).push(instruction);
    }
    return index;
}

async function readValue(session, frameId, expression) {
    const {result, presentationHint} = await session.customRequest("evaluate", {frameId, expression, context: "watch"});
    if (presentationHint?.attributes?.includes("failedEvaluation") || typeof result !== "string") {
        throw new Error("The debugger could not read a Y variable.");
    }
    return result;
}

async function setSourceStep(session, frameId, value) {
    const result = await session.customRequest("evaluate", {
        frameId, expression: "y_debug_step = " + value, context: "repl",
    });
    if (result.presentationHint?.attributes?.includes("failedEvaluation")) {
        throw new Error("The debugger could not change the Y source step.");
    }
}

function integer(value) {
    if (!/^-?(?:0[xX][0-9a-fA-F]+|\d+)$/.test(value.trim())) {
        throw new Error(value);
    }
    const number = Number(value);
    if (!Number.isSafeInteger(number)) {
        throw new Error("Invalid Y frame address.");
    }
    return number;
}

function word(value) {
    const spelling = value.trim();
    if (!/^-?(?:0[xX][0-9a-fA-F]+|\d+)$/.test(spelling)) {
        throw new Error("Invalid native debug value.");
    }
    return spelling.startsWith("-") ? -BigInt(spelling.slice(1)) : BigInt(spelling);
}

function pointer(value) {
    return "0x" + BigInt.asUintN(64, value).toString(16);
}

function textPreview(value, cropped = false) {
    const preview = Array.from(value.slice(0, textPreviewCharacters * 2)).slice(0, textPreviewCharacters).join("");
    return JSON.stringify(preview) + (cropped || preview.length < value.length ? "…" : "");
}

async function textHandlePreview(ticket, handle) {
    const text = handle === 0n ? "" : ticket.metadata.textLiterals?.[handle.toString()];
    if (text !== undefined) {
        return textPreview(text);
    }
    if (handle < 0n && ticket.metadata.ownedText) {
        ticket.textPreviews ??= new Map();
        if (!ticket.textPreviews.has(handle)) {
            ticket.textPreviews.set(handle, ownedTextPreview(ticket, -handle).catch(() => "<text view>"));
        }
        return ticket.textPreviews.get(handle);
    }
    return handle < 0n ? "<text view>" : "<invalid text>";
}

async function readBytes(ticket, address, count) {
    if (!count) {
        return new Uint8Array();
    }
    if (ticket.readMemory !== false) {
        try {
            const response = await ticket.session.customRequest("readMemory", {
                memoryReference: pointer(address), count,
            });
            const bytes = Buffer.from(response.data, "base64");
            if (bytes.length !== count) {
                throw new Error("Incomplete memory read.");
            }
            return bytes;
        } catch {
            ticket.readMemory = false;
        }
    }
    const bytes = new Uint8Array(count);
    const reads = [];
    for (let offset = 0; offset < count;) {
        const width = count - offset >= 8 ? 8 : 1;
        reads.push({offset, width});
        offset += width;
    }
    for (let start = 0; start < reads.length && ticket.isCurrent(); start += 16) {
        await Promise.all(reads.slice(start, start + 16).map(async ({offset, width}) => {
            const type = width === 8 ? "unsigned __int64" : "unsigned char";
            const cell = "(unsigned __int64)*(" + type + " *)" + pointer(address + BigInt(offset));
            const bits = BigInt.asUintN(width * 8, word(await ticket.read(cell)));
            for (let index = 0; index < width; ++index) {
                bytes[offset + index] = Number((bits >> BigInt(index * 8)) & 255n);
            }
        }));
    }
    return bytes;
}

async function ownedTextPreview(ticket, handle) {
    let current = word(await ticket.read("(unsigned __int64)y_debug_owned_texts"));
    const visited = new Set();
    while (current && visited.size < 1024 && !visited.has(current) && ticket.isCurrent()) {
        visited.add(current);
        const node = "((YOwnedText *)" + pointer(current) + ")";
        if (word(await ticket.read(node + "->handle")) === handle) {
            if (integer(await ticket.read(node + "->closed"))) {
                return "<expired text>";
            }
            const [address, length] = await Promise.all([
                ticket.read("(unsigned __int64)" + node + "->view.data"),
                ticket.read(node + "->view.bytes"),
            ]);
            const size = integer(length);
            if (size < 0) {
                throw new Error("Invalid UTF-8 text length.");
            }
            const count = Math.min(size, textPreviewCharacters * 4);
            const bytes = await readBytes(ticket, word(address), count);
            const value = new TextDecoder("utf-8", {fatal: true}).decode(bytes, {stream: count < size});
            return textPreview(value, count < size);
        }
        current = word(await ticket.read("(unsigned __int64)" + node + "->next"));
    }
    return current ? "<text view>" : "<expired text>";
}

async function literalBytes(ticket, handle) {
    const [table, count] = await Promise.all([
        ticket.read("(unsigned __int64)y_debug_byte_literals"),
        ticket.read("y_debug_byte_literal_count"),
    ]);
    const base = word(table);
    let first = 0;
    let last = integer(count);
    if (!base || last < 0 || last > 1000000) {
        return undefined;
    }
    while (first < last && ticket.isCurrent()) {
        const middle = first + Math.floor((last - first) / 2);
        const entry = `((const YByteLiteral *)${pointer(base)})[${middle}]`;
        const found = BigInt.asIntN(64, word(await ticket.read(entry + ".handle")));
        if (handle === found) {
            const [address, length] = await Promise.all([
                ticket.read("(unsigned __int64)" + entry + ".data"),
                ticket.read(entry + ".size"),
            ]);
            return {address: word(address), length: integer(length)};
        }
        if (handle > found) {
            last = middle;
        } else {
            first = middle + 1;
        }
    }
    return undefined;
}

async function ownedBytes(ticket, handle) {
    let current = word(await ticket.read("(unsigned __int64)y_debug_byte_buffers"));
    const visited = new Set();
    while (current && visited.size < 1024 && !visited.has(current) && ticket.isCurrent()) {
        visited.add(current);
        const node = "((YByteBuffer *)" + pointer(current) + ")";
        if (word(await ticket.read(node + "->handle")) === handle) {
            if (integer(await ticket.read(node + "->closed"))) {
                return undefined;
            }
            const [address, length] = await Promise.all([
                ticket.read("(unsigned __int64)" + node + "->data"),
                ticket.read(node + "->size"),
            ]);
            return {address: word(address), length: integer(length)};
        }
        current = word(await ticket.read("(unsigned __int64)" + node + "->next"));
    }
    return undefined;
}

async function byteViewPreview(ticket, variable, address) {
    const fields = new Map(variable.fields);
    const readField = name => ticket.read(`y_mem[${address + fields.get(name).slot}]`);
    const [rawHandle, rawLength, rawOffset] = await Promise.all([
        readField("handle"), readField("length"), variable.bytes === "span" ? readField("offset") : "0",
    ]);
    const handle = BigInt.asIntN(64, word(rawHandle));
    const length = integer(rawLength);
    const offset = integer(rawOffset);
    if (!handle) {
        return "<closed bytes>";
    }
    ticket.byteStorage ??= new Map();
    if (!ticket.byteStorage.has(handle)) {
        ticket.byteStorage.set(handle, handle < 0n ? literalBytes(ticket, handle) : ownedBytes(ticket, handle));
    }
    const storage = await ticket.byteStorage.get(handle);
    if (!storage || length < 0 || offset < 0 || offset > storage.length - length) {
        return "<invalid byte span>";
    }
    const count = Math.min(length, 16);
    const bytes = await readBytes(ticket, storage.address + BigInt(offset), count);
    const sample = Array.from(bytes, part => part.toString(16).padStart(2, "0")).join(" ");
    const description = `${length} ${length === 1 ? "byte" : "bytes"}${offset ? ` @${offset}` : ""}`;
    return count ? `${description} · ${sample}${count < length ? " …" : ""}` : description;
}

class NativeLocals {
    constructor(subscriptions, metadataFor, output) {
        this.sessions = new Map();
        this.changed = new vscode.EventEmitter();
        this.onDidChangeTreeData = this.changed.event;
        this.view = vscode.window.createTreeView(viewId, {treeDataProvider: this});
        this.output = output;
        subscriptions.push(this.changed, this.view,
            vscode.debug.registerDebugAdapterTrackerFactory("cppvsdbg", {
                createDebugAdapterTracker: session => {
                    const metadata = metadataFor(session.configuration.program);
                    if (metadata) {
                        return this.track(session, metadata);
                    }
                },
            }),
            vscode.debug.onDidChangeActiveDebugSession(() => this.refresh()),
            vscode.debug.onDidTerminateDebugSession(session => this.removeSession(session)));
        if (vscode.debug.onDidChangeActiveStackItem) {
            subscriptions.push(vscode.debug.onDidChangeActiveStackItem(() => this.refresh()));
        }
    }

    track(session, metadata) {
        const entry = {session, metadata, locations: indexLocations(metadata.locations)};
        this.sessions.set(session.id, entry);
        this.refresh();
        return {
            onWillReceiveMessage: message => {
                if (message.type === "request" && resumeCommands.has(message.command) && entry.pause) {
                    entry.resume = {seq: message.seq, pause: entry.pause};
                    entry.pause = undefined;
                    this.refresh();
                }
            },
            onDidSendMessage: message => {
                if (message.event === "stopped") {
                    entry.resume = undefined;
                    entry.pause = {threadId: message.body?.threadId};
                    if (entry.stepThread !== undefined) {
                        const threadId = entry.stepThread;
                        entry.stepThread = undefined;
                        entry.clearStep = session.customRequest("stackTrace", {threadId, startFrame: 0, levels: 1})
                            .then(({stackFrames}) => {
                                if (stackFrames[0]) {
                                    return setSourceStep(session, stackFrames[0].id, 0);
                                }
                            }).catch(() => {});
                    }
                    this.refresh();
                } else if (message.event === "continued") {
                    entry.resume = entry.pause = undefined;
                    this.refresh();
                } else if (message.event === "terminated" || message.event === "exited") {
                    this.removeSession(session);
                } else if (entry.resume && message.type === "response" && message.request_seq === entry.resume.seq) {
                    if (!message.success) {
                        entry.pause = entry.resume.pause;
                        this.refresh();
                    }
                    entry.resume = undefined;
                }
            },
            onExit: () => this.removeSession(session),
        };
    }

    removeSession(session) {
        if (this.sessions.delete(session.id)) {
            this.refresh();
        }
    }

    refresh() {
        const active = vscode.debug.activeDebugSession;
        const entry = this.sessions.get(active?.id);
        const focused = vscode.debug.activeStackItem;
        const selection = focused?.session?.id === active?.id ? focused : undefined;
        this.current = entry?.pause && {...entry, selection};
        if (Boolean(entry) !== this.shown) {
            this.shown = Boolean(entry);
            void vscode.commands.executeCommand("setContext", "y.nativeDebugActive", this.shown);
        }
        this.view.message = entry?.pause ? undefined : "Pause the program to see Y locals.";
        this.changed.fire();
    }

    async sourceFrame(ticket, selection) {
        const {session, metadata, locations, pause} = ticket;
        let threadId = selection?.threadId ?? pause.threadId;
        if (threadId === undefined) {
            const {threads} = await session.customRequest("threads");
            threadId = threads[0]?.id;
        }
        if (threadId === undefined) {
            return undefined;
        }
        const {stackFrames} = await session.customRequest("stackTrace", {threadId, startFrame: 0, levels: 64});
        const frame = selection && "frameId" in selection
            ? stackFrames.find(candidate => candidate.id === selection.frameId) : stackFrames[0];
        const source = frame?.source?.path;
        const candidates = source && locations.get(sourceKey(source, frame.line));
        if (!candidates || this.current?.pause !== pause) {
            return undefined;
        }
        const read = expression => readValue(session, frame.id, expression);
        const [pc, base] = (await Promise.all([read("y_pc"), read(`y_mem[${metadata.frameRegister}]`)])).map(integer);
        const location = candidates.reduce((nearest, candidate) =>
            Math.abs(pc - candidate) < Math.abs(pc - nearest) ? candidate : nearest);
        return {threadId, frame, read, location, anchor: candidates[0], base};
    }

    async stepSource(mode) {
        const ticket = this.current;
        const nativeCommand = "workbench.action.debug." + mode;
        if (!ticket?.metadata.sourceStep) {
            return vscode.commands.executeCommand(nativeCommand);
        }
        const entry = this.sessions.get(ticket.session.id);
        let armed;
        try {
            await entry.clearStep;
            const position = await this.sourceFrame(ticket, {threadId: ticket.selection?.threadId});
            if (position && 0 <= position.base && position.base <= ticket.metadata.memorySize) {
                const stride = BigInt(ticket.metadata.memorySize + 1);
                const location = (BigInt(position.anchor) + 1n) * stride + BigInt(position.base);
                const request = 4n * location + sourceStepModes[mode];
                await setSourceStep(ticket.session, position.frame.id, request);
                armed = position;
                entry.stepThread = position.threadId;
                return await ticket.session.customRequest("continue", {threadId: position.threadId});
            }
        } catch (error) {
            if (armed && entry.pause === ticket.pause) {
                entry.stepThread = undefined;
                await setSourceStep(ticket.session, armed.frame.id, 0).catch(() => {});
            }
            this.output.appendLine("Y source step: " + error.message);
        }
        return vscode.commands.executeCommand(nativeCommand);
    }

    async loadLocals(ticket) {
        const position = await this.sourceFrame(ticket, ticket.selection);
        if (!position || this.current !== ticket) {
            return [];
        }
        const {location, base, read} = position;
        const {metadata} = ticket;
        const contains = scope => scope.start <= location && location < scope.end;
        const fn = metadata.functions.find(contains);
        const visible = new Map((fn?.variables ?? metadata.globals).map(([name, variable]) => [name, {variable, base: fn ? base : 0}]));
        for (const block of metadata.blocks.filter(contains)) {
            for (const [name, variable] of block.variables) {
                visible.set(name, {variable, base});
            }
        }
        ticket.read = read;
        ticket.isCurrent = () => this.current === ticket;
        return this.readVariables(ticket, Array.from(visible, ([name, value]) => ({name, ...value})));
    }

    async readVariables(ticket, inputs) {
        const rows = [];
        for (let start = 0; start < inputs.length && this.current === ticket; start += 16) {
            rows.push(...await Promise.all(inputs.slice(start, start + 16).map(async ({name, variable, base}) => {
                try {
                    const {address, dimensions} = await this.locateVariable(ticket, variable, base);
                    return await this.describe(ticket, name, variable, address, dimensions);
                } catch {
                    return {ticket, name, value: "Unavailable", type: variable.kind};
                }
            })));
        }
        return rows;
    }

    checkAddress(ticket, address, width = 1) {
        if (!Number.isSafeInteger(address) || !Number.isSafeInteger(width)
                || address < 0 || width < 0 || address + width > ticket.metadata.memorySize) {
            throw new Error("A Y variable is outside its frame.");
        }
        return address;
    }

    async locateVariable(ticket, variable, base) {
        const slot = this.checkAddress(ticket, base + variable.slot);
        const address = variable.indirect ? integer(await ticket.read(`y_mem[${slot}]`)) : slot;
        const shape = variable.shape ?? [];
        const dimensions = variable.lengthSlot == null ? shape
            : [integer(await ticket.read(`y_mem[${this.checkAddress(ticket, base + variable.lengthSlot)}]`)), ...shape];
        return {address, dimensions};
    }

    async variantValue(ticket, variable, address, depth) {
        const fields = new Map(variable.fields);
        const readWord = async (field, base = address) => {
            const slot = this.checkAddress(ticket, base + field.slot);
            return BigInt.asIntN(64, word(await ticket.read(`y_mem[${slot}]`)));
        };
        const errorPreview = async (errorFields, base, label) => {
            const [code, message] = await Promise.all([
                readWord(errorFields.get("code"), base), readWord(errorFields.get("message"), base),
            ]);
            return `${label}(${code}, ${await textHandlePreview(ticket, message)})`;
        };
        if (variable.variant === "optional-text") {
            const owner = await readWord(fields.get("owner"));
            return owner > 0n ? `Some(${await textHandlePreview(ticket, -owner)})` : "None";
        }
        if (variable.variant === "error") {
            return errorPreview(fields, address, "Error");
        }

        const optional = variable.variant === "option";
        const present = await readWord(fields.get(optional ? "present" : "succeeded"));
        if (!present && optional) {
            return "None";
        }
        if (!present) {
            const failure = fields.get("failure");
            const {address: error} = await this.locateVariable(ticket, failure, address);
            return errorPreview(new Map(failure.fields), error, "Err");
        }
        const payload = fields.get("payload");
        const {address: valueAddress, dimensions} = await this.locateVariable(ticket, payload, address);
        let value = "";
        if (dimensions.length || payload.fields?.length || !/(^|::)Unit$/.test(payload.kind)) {
            value = (await this.describe(ticket, "payload", payload, valueAddress, dimensions, depth + 1)).value;
        }
        return `${optional ? "Some" : "Ok"}(${value})`;
    }

    async describe(ticket, name, variable, address, shape, depth = 0) {
        if (shape.some(dimension => !Number.isSafeInteger(dimension) || dimension < 0
                || dimension > ticket.metadata.memorySize)) {
            throw new Error("A Y array has an invalid dimension.");
        }
        const cellCount = shape.reduce((size, dimension) => size * dimension, variable.width ?? 1);
        this.checkAddress(ticket, address, cellCount);
        const type = variable.kind + shape.map(dimension => `[${dimension}]`).join("");
        if (shape.length || variable.fields) {
            let value = type;
            if (!shape.length && variable.bytes) {
                value = await byteViewPreview(ticket, variable, address).catch(() => type);
            } else if (!shape.length && variable.variant && depth < 3) {
                value = await this.variantValue(ticket, variable, address, depth).catch(() => type);
            }
            return {ticket, name, value, type, variable, address, shape};
        }
        const cell = `y_mem[${address}]`;
        const expression = variable.kind === "real" ? `*(double *)&${cell}`
            : variable.kind === "bool" ? `${cell} != 0` : cell;
        const raw = await ticket.read(expression);
        if (variable.kind === "text") {
            const handle = BigInt.asIntN(64, word(raw));
            const value = await textHandlePreview(ticket, handle);
            return {ticket, name, value, type};
        }
        return {ticket, name, value: raw, type};
    }

    getTreeItem(row) {
        const hasChildren = row.shape?.length ? row.shape[0] > 0 : Boolean(row.variable?.fields?.length);
        const item = new vscode.TreeItem(row.name, hasChildren ? vscode.TreeItemCollapsibleState.Collapsed
            : vscode.TreeItemCollapsibleState.None);
        item.description = row.value;
        item.tooltip = row.type;
        return item;
    }

    async getChildren(row) {
        const ticket = this.current;
        if (!ticket || row && row.ticket !== ticket) {
            return [];
        }
        let values;
        if (!row) {
            ticket.root ??= this.loadLocals(ticket).catch(error => {
                if (this.current === ticket) {
                    this.output.appendLine(`Y Locals: ${error.message}`);
                }
                return [];
            });
            values = await ticket.root;
        } else if (!row.shape?.length) {
            if (!row.variable?.fields) {
                return [];
            }
            values = await this.readVariables(ticket, row.variable.fields.map(([name, variable]) =>
                ({name, variable, base: row.address})));
        } else {
            const [length, ...rest] = row.shape;
            const stride = rest.reduce((size, dimension) => size * dimension, row.variable.width ?? 1);
            const start = row.start ?? 0;
            if (row.start === undefined && length > arrayPageSize) {
                return Array.from({length: Math.ceil(length / arrayPageSize)}, (_, page) => {
                    const index = page * arrayPageSize;
                    return {...row, name: `[${index}–${Math.min(index + arrayPageSize, length) - 1}]`, start: index};
                });
            }
            values = await Promise.all(Array.from({length: Math.min(arrayPageSize, length - start)}, (_, offset) => {
                const index = start + offset;
                return this.describe(ticket, `[${index}]`, row.variable, row.address + index * stride, rest)
                    .catch(() => ({ticket, name: `[${index}]`, value: "Unavailable", type: row.variable.kind}));
            }));
        }
        return this.current === ticket ? values : [];
    }
}

module.exports = {NativeLocals};
