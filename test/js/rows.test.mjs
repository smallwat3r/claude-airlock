// The rows of a conversation's events as they are drawn (Timeline of
// components/events.js): each once as it comes, not again as a page more
// is read or as the trace of a followed session is read again, which drew
// every row held each time, thousands of them in a long conversation. A
// row held reads its event whole of the trace its list was read from
// last. Drawn in node's stand-in for a page (drawing.mjs), fetch stood in
// for as the server answers.

import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { h, render } from "preact";
import { Timeline } from "/assets/js/components/events.js";
import { drawing, found, hasClass, until } from "./drawing.mjs";

const realFetch = globalThis.fetch;
/** @type {ReturnType<typeof drawing>} */
let page;
beforeEach(() => {
  page = drawing();
});
afterEach(() => {
  render(null, page.root);
  page.end();
  globalThis.fetch = realFetch;
});

// Of a list the oldest first, the newest held read again with what came
// after them as the trace is made again (OVERLAP of events.js)
const OVERLAP = 100;

/**
 * The event at a place of the trace, a call of Claude's as most are
 * @param {number} i
 */
const eventOf = (i) => ({
  i,
  t: 1_765_000_000 + i,
  who: "claude",
  what: "read",
  call: true,
  wrong: 0,
  link: String(i + 1),
  part: "",
  lines: [`file_path: src/file${i}.ts`],
  more_lines: 0,
  alerts: [],
});

/**
 * A server of one conversation whose trace is made at trace.made, of
 * trace.events events: its pages of them, the oldest first, and each
 * whole. What was asked for is kept, from /events on.
 * @param {{ made: number, events: number }} trace
 */
function serving(trace) {
  /** @type {string[]} */
  const asked = [];
  globalThis.fetch = async (address, { signal } = {}) => {
    signal?.throwIfAborted();
    const url = new URL(String(address), "http://page");
    asked.push(url.pathname.slice(url.pathname.indexOf("/events")) + url.search);
    if (url.pathname.endsWith("/events")) {
      const offset = Number(url.searchParams.get("offset"));
      const limit = Number(url.searchParams.get("limit"));
      const end = Math.min(trace.events, offset + limit);
      const events = Array.from({ length: Math.max(0, end - offset) }, (_, at) =>
        eventOf(offset + at),
      );
      const total = trace.events;
      return Response.json({ schema: 1, events, made: trace.made, total, all: total });
    }
    const index = Number(url.pathname.split("/").at(-1));
    return Response.json({
      schema: 1,
      made: trace.made,
      event: { ...eventOf(index), values: null },
    });
  };
  return asked;
}

/**
 * The log of a followed conversation drawn, as its trace was read last:
 * a new reading of it each time
 * @param {{ made: number, events: number }} trace
 */
function drawn(trace) {
  const read = {
    made: trace.made,
    events: trace.events,
    agents: [],
    figures: { calls: trace.events },
    tally: { wrong: 0, kinds: {} },
  };
  render(h(Timeline, { slug: "api-1", id: "c-1", trace: read, live: true, tail: true }), page.root);
}

const rows = () => found(page.root, (element) => element.getAttribute("data-event") !== null);

/** The rows of the first two pages, read as the reader asks for more */
async function twoPages() {
  await until(() => rows().length === 200, "the first page");
  const more = found(page.root, (element) => hasClass(element, "log-more"))[0];
  assert.ok(more);
  more.click();
  await until(() => rows().length === 400, "the page after");
}

test("a page more draws its own rows, none of those held", async () => {
  const trace = { made: 1, events: 450 };
  serving(trace);
  drawn(trace);
  await until(() => rows().length === 200, "the first page");
  page.restart();
  await twoPages();
  assert.equal(page.drawn.get("EventRow"), 200);
  assert.equal(Math.min(...page.places), 200);
});

test("a trace read again draws the rows it read again, none of those before", async () => {
  const trace = { made: 1, events: 400 };
  serving(trace);
  drawn(trace);
  await twoPages();
  // Read again as it was made: the log is drawn again, none of its rows
  page.restart();
  drawn(trace);
  assert.equal(page.drawn.get("Timeline"), 1);
  assert.equal(page.drawn.get("EventRow") ?? 0, 0);
  // Made again with five events more: the last held are read again with
  // them, and those alone drawn
  trace.made = 2;
  trace.events = 405;
  drawn(trace);
  await until(() => rows().length === 405, "the events that came");
  assert.equal(page.drawn.get("EventRow"), OVERLAP + 5);
  assert.equal(Math.min(...page.places), 400 - OVERLAP);
});

test("a row not drawn again as the trace was read again reads its event of the trace read then", async () => {
  const trace = { made: 1, events: 400 };
  const asked = serving(trace);
  drawn(trace);
  await twoPages();
  trace.made = 2;
  trace.events = 405;
  drawn(trace);
  await until(() => rows().length === 405, "the events that came");
  page.restart();
  const row = rows().find((element) => element.getAttribute("data-event") === "10");
  const head = row && found(row, (element) => hasClass(element, "ev__head"))[0];
  assert.ok(head);
  head.click();
  await until(() => asked.includes("/events/10?made=2"), "the event asked for");
  await until(() => row.textContent.includes("past what the dashboard keeps whole"), "the event");
  assert.deepEqual(
    asked.filter((address) => address.startsWith("/events/")),
    ["/events/10?made=2"],
  );
  assert.deepEqual(page.places, [10, 10]);
});
