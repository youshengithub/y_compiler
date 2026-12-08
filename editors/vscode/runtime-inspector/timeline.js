"use strict";

const bucketCount = 16;

function waitChain(threads, selected) {
    const steps = [];
    const visited = new Set();
    let thread = threads.get(selected);
    while (thread) {
        if (visited.has(thread.id)) return { steps, cycle: thread };
        steps.push(thread);
        visited.add(thread.id);
        thread = threads.get(thread.wait?.targetThreadId);
    }
    return { steps };
}

function eventTime(event) {
    return event.us ?? event.ms * 1000;
}

function waitIntervals(events) {
    const waitStarts = new Map();
    const waitEnds = new Map();
    for (const event of events) {
        if (!event.resource) continue;
        const key = JSON.stringify([event.threadId, event.resource.kind, event.resource.handle]);
        if (event.kind === "waitStart") {
            waitStarts.set(key, event);
        } else if (event.kind === "waitEnd") {
            const first = waitStarts.get(key);
            if (first) waitEnds.set(event.id, first);
            waitStarts.delete(key);
        }
    }
    return { ends: waitEnds, open: new Set([...waitStarts.values()].map(event => event.id)) };
}

function eventDuration(event, waits) {
    if (event.durationUs !== undefined) return event.durationUs;
    const first = waits.ends.get(event.id);
    return first ? eventTime(event) - eventTime(first) : undefined;
}

function traceLanes(events, visible, discarded, waits = waitIntervals(events)) {
    if (!visible.length) return;
    const start = discarded ? eventTime(events[0]) : 0;
    const end = eventTime(events.at(-1));
    const width = Math.max(1, end - start);
    const position = time => (Math.max(start, Math.min(time, end)) - start) / width;
    const rows = new Map();
    for (const event of visible) {
        if (!rows.has(event.threadId)) {
            rows.set(event.threadId, { id: event.threadId, name: event.threadName, points: new Map(), spans: [] });
        }
        const row = rows.get(event.threadId);
        const time = eventTime(event);
        const bucket = Math.min(bucketCount - 1, Math.floor(position(time) * bucketCount));
        if (!row.points.has(bucket)) row.points.set(bucket, []);
        row.points.get(bucket).push(event);
        const first = waits.ends.get(event.id);
        const open = waits.open.has(event.id);
        const external = event.kind === "hostCall" || event.kind === "foreignCall";
        const spanStart = first ? eventTime(first) : open ? time : external && event.durationUs > 0
            ? time - event.durationUs : undefined;
        const spanEnd = open ? end : time;
        if (spanStart !== undefined && spanEnd > Math.max(start, spanStart)) {
            row.spans.push({ from: position(spanStart), to: position(spanEnd), kind: external ? "external" : "wait",
                clipped: spanStart < start, open });
        }
    }
    return { start, end, rows: [...rows.values()].sort((left, right) => left.id - right.id) };
}

if (typeof module !== "undefined" && module.exports) {
    module.exports = { bucketCount, eventDuration, eventTime, traceLanes, waitChain, waitIntervals };
}
