// The events of a conversation (components/events.js): the joining of a
// page to those shown, of a trace that a running session makes grow
// between two pages.

import assert from "node:assert/strict";
import { test } from "node:test";
import { eventKeys, fromStart, withPage } from "/assets/js/components/events.js";

const event = (i) => ({
  i,
  t: 1796900000 + i,
  who: "claude",
  what: "bash",
  call: true,
  wrong: 0,
  link: String(i),
  lines: [`event number ${i}`],
  more_lines: 0,
  alerts: [],
});

// A conversation as the API pages it, the newest first: made again, as a
// live trace is, each time it is told to grow
class Conversation {
  made = 1;
  requests = [];

  constructor(count) {
    this.count = count;
  }

  grow(by) {
    this.count += by;
    this.made += 1;
  }

  // told(request): what happens to the conversation as each page is asked for
  reader(told = () => {}) {
    return async (offset, limit) => {
      told(this.requests.length);
      this.requests.push([offset, limit]);
      const places = Array.from({ length: this.count }, (_, at) => this.count - 1 - at);
      return {
        schema: 1,
        made: this.made,
        total: this.count,
        all: this.count,
        offset,
        events: places.slice(offset, offset + limit).map(event),
      };
    };
  }
}

const places = (held) => held.events.map((one) => one.i);
const NOTHING = { events: [], made: null, total: 0, all: 0 };

function assertNewestFirst(held) {
  const shown = places(held);
  assert.deepEqual(
    shown,
    shown.toSorted((a, b) => b - a),
  );
  assert.equal(new Set(shown).size, shown.length, "an event is shown twice");
}

test("the first page is shown as it came, a page of the same trace after it", async () => {
  const read = new Conversation(450).reader();
  const first = withPage(NOTHING, await read(0, 200));
  assert.deepEqual(places(first).slice(0, 3), [449, 448, 447]);
  assert.equal(first.made, 1);
  const second = withPage(first, await read(200, 200));
  assert.equal(second.events.length, 400);
  assert.equal(second.total, 450);
  assertNewestFirst(second);
});

test("a page of a trace made again is not put after the pages of the one before", async () => {
  const conversation = new Conversation(1000);
  const read = conversation.reader();
  const first = withPage(NOTHING, await read(0, 200));
  conversation.grow(250);
  // The page at the same offset is now of events newer than those held
  const page = await read(200, 200);
  assert.deepEqual([page.events[0].i, page.events.at(-1).i], [1049, 850]);
  assert.equal(withPage(first, page), null);
});

test("a page that says another total is of another list, whatever it says of when", async () => {
  const conversation = new Conversation(1000);
  const read = conversation.reader();
  const first = withPage(NOTHING, await read(0, 200));
  conversation.count += 50;
  assert.equal(withPage(first, await read(200, 200)), null);
});

test("an event a later page gives again is shown once", async () => {
  const read = new Conversation(300).reader();
  const first = withPage(NOTHING, await read(0, 200));
  const overlapping = withPage(first, await read(150, 200));
  assert.equal(overlapping.events.length, 300);
  assertNewestFirst(overlapping);
});

test("a list whose trace grew by more than a page is read again from its start, in order", async () => {
  const conversation = new Conversation(1000);
  const read = conversation.reader();
  const first = withPage(NOTHING, await read(0, 200));
  conversation.grow(250);
  assert.equal(withPage(first, await read(200, 200)), null);
  const again = await fromStart(read, 400);
  assert.equal(again.made, 2);
  assert.equal(again.total, 1250);
  assert.deepEqual([again.events[0].i, again.events.at(-1).i], [1249, 850]);
  assertNewestFirst(again);
  // And the page after it comes after it
  const further = withPage(again, await read(400, 200));
  assert.deepEqual(places(further).slice(398, 402), [851, 850, 849, 848]);
});

test("a list read from its start is of one trace, read again when it is made again meanwhile", async () => {
  const conversation = new Conversation(2000);
  // The session writes as the second page is asked for, twice over
  const read = conversation.reader((request) => {
    if (request === 1 || request === 3) conversation.grow(10);
  });
  const held = await fromStart(read, 1200);
  assert.equal(held.made, 3);
  assert.equal(held.events.length, 1200);
  assert.deepEqual([held.events[0].i, held.events.at(-1).i], [2019, 820]);
  assertNewestFirst(held);
  assert.deepEqual(
    conversation.requests.map(([offset]) => offset),
    [0, 500, 0, 500, 0, 500, 1000],
  );
});

test("a trace made again at each page is read a few times, then shown as far as one trace went", async () => {
  const conversation = new Conversation(5000);
  const read = conversation.reader(() => conversation.grow(1));
  const held = await fromStart(read, 1200);
  assert.equal(held.events.length, 500);
  assertNewestFirst(held);
  assert.equal(conversation.requests.length, 6);
});

test("a list shorter than what is wanted is read to its end, and a page that adds nothing ends it", async () => {
  const short = new Conversation(120);
  const all = await fromStart(short.reader(), 400);
  assert.equal(all.events.length, 120);
  assert.equal(short.requests.length, 1);

  // A server that says more than it gives
  const lying = new Conversation(120);
  const read = lying.reader();
  const held = await fromStart(
    async (offset, limit) => ({ ...(await read(offset, limit)), total: 900 }),
    400,
  );
  assert.equal(held.events.length, 120);
  assert.equal(lying.requests.length, 2);
});

test("an event keeps its key as a record that came late moves its place", () => {
  const before = [event(5), event(6), event(7)];
  // One more now comes before the last two, which each have the next place
  const late = { ...event(99), t: event(5).t + 0.5 };
  const after = [event(5), { ...late, i: 6 }, { ...event(6), i: 7 }, { ...event(7), i: 8 }];
  const [five, six, seven] = eventKeys(before);
  assert.deepEqual(eventKeys(after), [five, eventKeys([late])[0], six, seven]);
});

test("events that say the same have a key each", () => {
  const twins = [event(1), { ...event(1), i: 2 }, { ...event(1), i: 3 }, event(4)];
  const keys = eventKeys(twins);
  assert.equal(new Set(keys).size, 4);
  // The same keys when the list is read again as it is
  assert.deepEqual(eventKeys(twins), keys);
});

test("what a session names its tools cannot give two events one key", () => {
  // The parts of a key run together: one tool named as another's name and link
  const forged = [
    { ...event(1), what: "a b", link: "" },
    { ...event(1), i: 2, what: "a", link: "b " },
  ];
  assert.equal(new Set(eventKeys(forged)).size, 2);
});
