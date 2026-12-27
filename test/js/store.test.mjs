// What the pages share (store.js): the log of what the running sessions
// do, kept the latest first and changed once for all the stream tells
// within a moment.

import assert from "node:assert/strict";
import { afterEach, beforeEach, mock, test } from "node:test";
import {
  activity,
  addAbsence,
  addActivity,
  addNote,
  notes,
  onActivity,
  withActivity,
} from "/assets/js/store.js";

// How long the store gathers what the stream tells, and how many it keeps
const GATHER_MS = 100;
const MOST = 300;

const told = (t, seq = 0, line = "") => ({
  project: "web-1",
  conversation: null,
  run: null,
  event: { i: -1, t, who: "claude", what: "bash", lines: [line] },
  seq,
});
const times = (list) => list.map((item) => item.event.t);
const lines = (list) => list.map((item) => item.event.lines[0]);

test("the log is the latest first by when each happened, not by when it was told", () => {
  const kept = withActivity([], [told(10), told(30), told(20)]);
  assert.deepEqual(times(kept), [30, 20, 10]);
  // Health read late, of before what the transcript said since
  assert.deepEqual(times(withActivity(kept, [told(15)])), [30, 20, 15, 10]);
});

test("of events of the same time the last told is first", () => {
  const kept = withActivity([], [told(10, 1, "a"), told(10, 2, "b"), told(10, 3, "c")]);
  assert.deepEqual(lines(kept), ["c", "b", "a"]);
});

test("an event that does not say when it happened is taken for the latest", () => {
  const kept = withActivity([told(50)], [told(NaN, 1, "no time"), told(null, 2, "nor this")]);
  assert.deepEqual(lines(kept), ["nor this", "no time", ""]);
});

test("the log keeps so many, the oldest let go, and one older than all of them is not kept", () => {
  const full = withActivity(
    [],
    Array.from({ length: MOST }, (_, at) => told(1000 + at)),
  );
  assert.equal(full.length, MOST);
  const newer = withActivity(full, [told(5000)]);
  assert.equal(newer.length, MOST);
  assert.equal(newer[0].event.t, 5000);
  assert.equal(newer.at(-1).event.t, 1001);
  // Older than all: the list is the one given, nothing to draw again
  assert.equal(withActivity(full, [told(1)]), full);
  assert.equal(withActivity(full, []), full);
});

test("an event another following tells again is kept once, two alike of one following twice", () => {
  const by = (following, id, t, line) => ({ ...told(t, 0, line), id, following });
  const kept = withActivity([], [by(1, "a", 10, "first"), by(1, "b", 20, "alike")]);
  // Logged at the same moment and saying the same, two requests are two
  const twice = withActivity(kept, [by(1, "b", 20, "alike")]);
  assert.deepEqual(lines(twice), ["alike", "alike", "first"]);
  // Followed anew: the last events from before, then what is new
  const more = withActivity(twice, [
    by(2, "a", 10, "first, again"),
    by(2, "b", 20, "alike, again"),
    by(2, "c", 30, "new"),
  ]);
  assert.deepEqual(lines(more), ["new", "alike", "alike", "first"]);
  // Nothing to draw again for those alone
  assert.equal(withActivity(more, [by(3, "a", 10, "first, once more")]), more);
  // Told by both before the log changed, as a page its browser holds
  // back gathers them
  const both = withActivity([], [by(1, "a", 10, "first"), by(2, "a", 10, "first, again")]);
  assert.deepEqual(lines(both), ["first"]);
});

test("more events than are kept come to the latest of them, in order", () => {
  const more = Array.from({ length: 2000 }, (_, at) => told(at));
  const kept = withActivity([], more);
  assert.equal(kept.length, MOST);
  assert.deepEqual([kept[0].event.t, kept.at(-1).event.t], [1999, 1700]);
  assert.deepEqual(
    times(kept),
    times(kept).toSorted((a, b) => b - a),
  );
});

beforeEach(() => {
  mock.timers.enable({ apis: ["setTimeout"] });
});

afterEach(() => {
  mock.timers.reset();
});

test("the log changes once for all the stream tells within a moment", () => {
  let changes = -1;
  const stop = activity.subscribe(() => (changes += 1));
  const before = activity.value;
  for (let at = 0; at < 2000; at += 1) addActivity(told(at, 0, `line ${at}`));
  // Nothing yet, the page is not drawn again for each
  assert.equal(changes, 0);
  assert.equal(activity.value, before);
  mock.timers.tick(GATHER_MS);
  assert.equal(changes, 1);
  assert.equal(activity.value.length, MOST);
  assert.equal(activity.value[0].event.lines[0], "line 1999");
  // Each with its number in the order the stream told of it, its key
  const numbers = activity.value.map((item) => item.seq);
  assert.equal(new Set(numbers).size, MOST);
  assert.ok(numbers[0] > numbers[1]);

  // What comes after is gathered anew
  addActivity(told(9000, 0, "later"));
  assert.equal(changes, 1);
  mock.timers.tick(GATHER_MS);
  assert.equal(changes, 2);
  assert.equal(activity.value[0].event.lines[0], "later");
  mock.timers.tick(10 * GATHER_MS);
  assert.equal(changes, 2);
  stop();
});

test("a page is told of each event as the stream tells it, not once the log has it", () => {
  const heard = [];
  const stop = onActivity((item) => heard.push(item.event.lines[0]));
  addActivity(told(100, 0, "first"));
  addActivity(told(101, 0, "second"));
  assert.deepEqual(heard, ["first", "second"]);
  // No longer once it let go
  stop();
  addActivity(told(102, 0, "third"));
  assert.deepEqual(heard, ["first", "second"]);
  mock.timers.tick(GATHER_MS);
});

test("the page was out of sight in one note, the latest, and none for a moment", () => {
  addNote({ project: "api-1", text: "DATED AHEAD" });
  // One for each return to the page pushed this one out
  for (let at = 1; at <= 60; at += 1) addAbsence({ project: null, text: `away ${at}` }, 60);
  addNote({ project: "api-1", text: "after" });
  assert.deepEqual(
    notes.value.map((note) => note.text),
    ["after", "away 60", "DATED AHEAD"],
  );
  addAbsence({ project: null, text: "a moment" }, 0.05);
  assert.equal(notes.value.length, 3);
  addAbsence({ project: null, text: "again" }, 60);
  assert.deepEqual(
    notes.value.map((note) => note.text),
    ["again", "after", "DATED AHEAD"],
  );
});
