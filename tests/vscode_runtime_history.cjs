"use strict";

const assert = require("node:assert/strict");
const { test } = require("node:test");
const { PauseHistory } = require("../editors/vscode/runtime-inspector/history");
const { bucketCount, eventDuration, traceLanes, waitChain, waitIntervals } = require("../editors/vscode/runtime-inspector/timeline");

const local = (value, slot = 11) => ({ value, type: "int", memory: { slot, length: 1 } });

test("follows known thread dependencies and identifies a circular wait", () => {
    const thread = (id, targetThreadId) => ({ id, wait: { kind: "mutex", handle: id, targetThreadId } });
    const main = thread(1, 2);
    const worker = thread(2, 3);
    const terminal = { id: 3, paused: true };
    const threads = new Map([[1, main], [2, worker], [3, terminal]]);
    assert.deepEqual(waitChain(threads, 1), { steps: [main, worker, terminal] });
    threads.delete(3);
    assert.deepEqual(waitChain(threads, 1), { steps: [main, worker] });
    const cyclic = thread(3, 2);
    threads.set(3, cyclic);
    assert.deepEqual(waitChain(threads, 1), { steps: [main, worker, cyclic], cycle: worker });
});

test("aligns event lanes, groups nearby events and pairs waits within each thread", () => {
    const resource = { kind: "mutex", handle: 7 };
    const events = [
        { id: 1, threadId: 1, us: 100, kind: "waitStart", resource },
        { id: 2, threadId: 2, us: 110, kind: "waitStart", resource },
        { id: 3, threadId: 1, us: 120, kind: "return" },
        { id: 4, threadId: 2, us: 1500, kind: "waitEnd", resource },
        { id: 5, threadId: 1, us: 1800, kind: "waitEnd", resource },
        { id: 6, threadId: 2, us: 2400, kind: "foreignCall", durationUs: 300 },
    ];
    const chart = traceLanes(events, events, 0);
    const [main, worker] = chart.rows;
    assert.deepEqual([chart.start, chart.end], [0, 2400]);
    assert.deepEqual(main.points.get(0).map(event => event.id), [1, 3]);
    assert.deepEqual(worker.points.get(bucketCount - 1).map(event => event.id), [6]);
    assert.deepEqual(main.spans, [{ from: 100 / 2400, to: 1800 / 2400, kind: "wait", clipped: false, open: false }]);
    assert.deepEqual(worker.spans.map(span => [span.kind, span.from, span.to]),
        [["wait", 110 / 2400, 1500 / 2400], ["external", 2100 / 2400, 1]]);
    assert.deepEqual(traceLanes(events, [events[3]], 0).rows[0].spans, [worker.spans[0]]);
    const waits = waitIntervals(events);
    assert.deepEqual(events.map(event => eventDuration(event, waits)),
        [undefined, undefined, undefined, 1390, 1700, 300]);
});

test("clips timed calls and leaves an unpaired wait end unfilled", () => {
    const resource = { kind: "join", handle: 2 };
    const events = [
        { id: 12, threadId: 1, ms: 2, kind: "waitEnd", resource },
        { id: 13, threadId: 1, ms: 3, kind: "waitStart", resource },
        { id: 14, threadId: 1, ms: 5, kind: "hostCall", durationUs: 4000 },
    ];
    const chart = traceLanes(events, events, 11);
    assert.equal(chart.start, 2000);
    assert.deepEqual(chart.rows[0].spans, [
        { from: 1 / 3, to: 1, kind: "wait", clipped: false, open: true },
        { from: 0, to: 1, kind: "external", clipped: true, open: false },
    ]);
    assert.equal(traceLanes(events, [], 11), undefined);
    assert.equal(eventDuration(events[0], waitIntervals(events)), undefined);
});

test("shows the previous value when the same invocation pauses again", () => {
    const history = new PauseHistory();
    const record = history.capture(1, 5, 2, "main.y:12");
    assert.equal(history.observe(record, "local", local("49")), undefined);
    assert.equal(history.capture(1, 5, 2, "main.y:12"), record);
    history.observe(record, "local", local("50")); // A debugger edit in the same pause.
    history.expand(record, "array", true);
    assert.equal(history.capture(1, 5, 3, "main.y:13"), record);
    assert.equal(history.observe(record, "local", local("51")), "50");
    assert.equal(record.previous.location, "main.y:12");
    assert.ok(record.expanded.has("array"));
    history.expand(record, "array", false);
    assert.equal(record.expanded.size, 0);
});

test("pins the observed values and raw words across multiple pauses and edits", () => {
    const history = new PauseHistory();
    const record = history.capture(1, 5, 2, "main.y:10");
    const page = hex => ({ offset: 0, region: { slot: 11, length: 1 }, words: [{ slot: 11, hex }] });
    history.observe(record, "total", local("49"));
    history.observeWords(record, "total", page("31"));
    history.pin(record, true);
    assert.equal(history.observe(record, "total", local("50")), "49");
    history.capture(1, 5, 3, "main.y:11");
    assert.equal(history.observe(record, "total", local("51")), "49");
    assert.equal(history.observeWords(record, "total", page("33"))[0].previousHex, "31");
    history.capture(1, 5, 4, "main.y:12");
    assert.equal(history.observe(record, "total", local("52")), "49");
    assert.equal(history.baseline(record).location, "main.y:10");
    assert.equal(history.baseline(history.capture(2, 5, 3, "main.y:12")), undefined);
    history.pin(record, false);
    assert.equal(history.observe(record, "total", local("52")), "51");
    assert.equal(history.observeWords(record, "total", page("34"))[0].previousHex, "33");
    assert.equal(history.baseline(record).location, "main.y:11");
});

test("does not compare with different threads, calls, bindings or reused slots", () => {
    const history = new PauseHistory();
    const original = history.capture(1, 4, 1, "main.y:1");
    history.observe(original, "outer-x", local("1"));
    assert.equal(history.observe(history.capture(2, 4, 2, "main.y:2"), "outer-x", local("2")), undefined);
    assert.equal(history.observe(history.capture(1, 5, 2, "main.y:2"), "outer-x", local("2")), undefined);
    const next = history.capture(1, 4, 2, "main.y:2");
    assert.equal(history.observe(next, "inner-x", local("2")), undefined);
    assert.equal(history.observe(next, "outer-x", local("2", 12)), undefined);
});

test("bounds saved frame and expansion state", () => {
    const history = new PauseHistory();
    const first = history.capture(1, 1, 1, "main.y:1");
    for (let id = 0; id < 20; id++) history.expand(first, id, true);
    assert.equal(first.expanded.size, 12);
    assert.equal(first.expanded.has(0), false);
    for (let activation = 2; activation <= 60; activation++) history.capture(1, activation, 1, "main.y:1");
    assert.equal(history.frames.size, 48);
    assert.equal(history.record(1, 1), undefined);
});

test("compares raw words only on the same page and storage range", () => {
    const history = new PauseHistory();
    const scope = history.capture(1, 9, 1, "main.y:3");
    const page = (hex, slot = 23, offset = 0) => ({ region: {slot, length: 128}, offset, words: [{hex}] });
    history.observeWords(scope, "items", page("0001"));
    history.expand(scope, "items", true, 64);
    history.capture(1, 9, 2, "main.y:4");
    assert.equal(scope.expanded.get("items"), 64);
    assert.deepEqual(history.observeWords(scope, "items", page("0002")), [{hex: "0002", previousHex: "0001"}]);
    assert.deepEqual(history.observeWords(scope, "items", page("0002", 23, 16)), [{hex: "0002"}]);
    assert.deepEqual(history.observeWords(scope, "items", page("0002", 53)), [{hex: "0002"}]);
});
