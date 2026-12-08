"use strict";

const assert = require("node:assert/strict");
const { test } = require("node:test");
const { PauseHistory } = require("../editors/vscode/runtime-inspector/history");

const local = (value, slot = 11) => ({ value, type: "int", memory: { slot, length: 1 } });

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
