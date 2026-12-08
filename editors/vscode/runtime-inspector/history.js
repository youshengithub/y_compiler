"use strict";

const frameLimit = 48;
const valueLimit = 512;
const expansionLimit = 12;
const memoryPageLimit = 12;

class PauseHistory {
    constructor() {
        this.frames = new Map();
    }

    clear() {
        this.frames.clear();
    }

    record(thread, activation) {
        return this.frames.get(JSON.stringify([thread, activation]));
    }

    capture(thread, activation, stop, location) {
        if (![thread, activation, stop].every(Number.isInteger)) return undefined;
        const key = JSON.stringify([thread, activation]);
        const existing = this.frames.get(key);
        const record = existing ?? { expanded: new Map(), scopeOffsets: new Map() };
        if (record.latest?.stop !== stop) {
            record.previous = record.latest;
            record.latest = { stop, location, values: new Map(), memoryPages: new Map() };
        }
        this.frames.delete(key);
        this.frames.set(key, record);
        if (this.frames.size > frameLimit) this.frames.delete(this.frames.keys().next().value);
        return record;
    }

    baseline(record) {
        return record?.pinned ?? record?.previous;
    }

    pin(record, enabled) {
        if (!enabled) {
            delete record.pinned;
            return;
        }
        const { stop, location, values, memoryPages } = record.latest;
        record.pinned = { stop, location, values: new Map(values), memoryPages: new Map(memoryPages) };
    }

    observe(record, key, row) {
        if (!record || !row.memory || row.expandable || !row.type) return undefined;
        const { value, type, memory: { slot, length } } = row;
        const values = record.latest.values;
        if (values.has(key) || values.size < valueLimit) values.set(key, { value, type, slot, length });
        const before = this.baseline(record)?.values.get(key);
        if (before?.type === type && before.slot === slot && before.length === length && before.value !== value) {
            return before.value;
        }
        return undefined;
    }

    expand(record, key, open, offset = 0) {
        if (!record) return;
        record.expanded.delete(key);
        if (open) {
            record.expanded.set(key, offset);
            if (record.expanded.size > expansionLimit) record.expanded.delete(record.expanded.keys().next().value);
        }
    }

    observeWords(record, key, page) {
        if (!record) return page.words;
        const pageKey = JSON.stringify([key, page.offset]);
        const {slot, length} = page.region;
        const words = page.words.map(({hex}) => hex);
        const current = record.latest.memoryPages;
        current.delete(pageKey);
        current.set(pageKey, {slot, length, words});
        if (current.size > memoryPageLimit) current.delete(current.keys().next().value);
        const previous = this.baseline(record)?.memoryPages.get(pageKey);
        if (!previous || previous.slot !== slot || previous.length !== length) return page.words;
        return page.words.map((word, index) => previous.words[index] && previous.words[index] !== word.hex
            ? { ...word, previousHex: previous.words[index] } : word);
    }
}

module.exports = { PauseHistory };
