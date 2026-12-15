// What the page says of the turns of a conversation (views/conversation/turns.js):
// where their time went, how long the bar of each is, how the one that
// runs works on to now, what the card of their tab says, and what the
// chart of the context marks across it (marksAt of components/chart.js).

import assert from "node:assert/strict";
import { test } from "node:test";
import { marksAt } from "/assets/js/components/chart.js";
import { NONE } from "/assets/js/format.js";
import {
  byToolSaid,
  compactionSaid,
  apiErrorSaid,
  contextMarks,
  lineShown,
  missSaid,
  shareOf,
  splitOf,
  switchSaid,
  timeSaid,
  turnBy,
  turnsCard,
  turnsOf,
} from "/assets/js/views/conversation/turns.js";

test("a turn's bar is as long against the longest, the model's share of it first", () => {
  assert.deepEqual(splitOf({ took: 20, model: 5 }, 40), { share: 0.5, model: 0.25 });
  assert.deepEqual(splitOf({ took: 40, model: 40 }, 40), { share: 1, model: 1 });
  // A turn that took no time, or turns none of which did
  assert.deepEqual(splitOf({ took: 0, model: 0 }, 40), { share: 0, model: 0 });
  assert.deepEqual(splitOf({ took: 0, model: 0 }, 0), { share: 0, model: 0 });
});

test("a turn that runs works on to a later time, the time past what was read its calls'", () => {
  const turn = { n: 3, start: 1000, took: 40, model: 15, tools: 25, running: true };
  assert.deepEqual(turnBy(turn, 1100), { ...turn, took: 100, tools: 85 });
  // Not before what was read of it, nor one that does not run
  assert.equal(turnBy(turn, 1030), turn);
  const over = { ...turn, running: false };
  assert.equal(turnBy(over, 1100), over);
});

test("the turns by a later time: the one that runs works on, the time of all and the longest with it", () => {
  const answer = /** @type {never} */ ({
    took: 100,
    tools: 60,
    model: 40,
    waited: 5,
    turns: [
      { n: 1, start: 0, took: 60, model: 30, tools: 30, running: false },
      { n: 2, start: 1000, took: 40, model: 10, tools: 30, running: true },
    ],
  });
  const later = turnsOf(answer, 1100);
  assert.deepEqual(
    later.turns.map((turn) => turn.took),
    [60, 100],
  );
  assert.deepEqual(
    [later.time.took, later.time.tools, later.time.model, later.time.waited],
    [160, 120, 40, 5],
  );
  assert.equal(later.longest, 100);
  // As they were read, of no later time
  const read = turnsOf(answer, null);
  assert.equal(read.turns, answer.turns);
  assert.deepEqual([read.time.took, read.time.tools, read.longest], [100, 60, 60]);
});

test("where the time went is said with the share of each, and the wait when there was one", () => {
  const time = { took: 20, model: 9, tools: 11, waited: 80 };
  assert.equal(
    timeSaid(time),
    "worked 20.0s: the model 9.0s (45%), its calls 11.0s (55%), waited 1m20s for prompts",
  );
  assert.equal(
    timeSaid({ ...time, waited: 0 }),
    "worked 20.0s: the model 9.0s (45%), its calls 11.0s (55%)",
  );
  assert.equal(timeSaid({ took: 0, model: 0, tools: 0, waited: 5 }), "worked 0ms");
  assert.equal(shareOf(1, 0), NONE);
});

test("the time of each tool is said in the order given, the longest first", () => {
  assert.equal(byToolSaid({ Bash: 14, Edit: 1 }), "Bash 14.0s, Edit 1.0s");
  assert.equal(byToolSaid({}), "");
});

test("the card of the turns says the longest and how many the user stopped", () => {
  const counted = { all: 3, longest: 95, interrupted: 0, took: 0, tools: 0, model: 0, waited: 0 };
  assert.deepEqual(turnsCard(counted), { count: 3, detail: "longest 1m35s" });
  assert.deepEqual(turnsCard({ ...counted, interrupted: 2 }), {
    count: 3,
    detail: "longest 1m35s, 2 stopped",
  });
  assert.deepEqual(turnsCard({ ...counted, all: 0 }), { count: 0, detail: "no prompt" });
});

test("a slow call's first line is left out where it says no more than why", () => {
  const call = { line: "$ make test", why: "Run the tests" };
  assert.equal(lineShown(/** @type {any} */ (call)), true);
  const agent = { line: "arg description: Look around", why: "Look around" };
  assert.equal(lineShown(/** @type {any} */ (agent)), false);
  assert.equal(lineShown(/** @type {any} */ ({ line: "", why: "" })), false);
});

test("a compaction is said with what started it and the tokens before and after", () => {
  const one = { t: 1, before: 180000, after: 12000, trigger: "auto" };
  assert.equal(compactionSaid(one), "compacted (auto), 180K to 12K");
  assert.equal(compactionSaid({ ...one, after: null }), "compacted (auto), 180K");
  // After alone says nothing of how much went
  assert.equal(compactionSaid({ ...one, before: null, trigger: "" }), "compacted");
  assert.equal(missSaid({ t: 1, read: 50000, why: "" }), "cache missed, 50K read anew");
  assert.equal(
    missSaid({ t: 1, read: 50000, why: "a pause" }),
    "cache missed, 50K read anew: a pause",
  );
});

test("the chart marks the turns, compactions, misses, switches and errors of the API, in order", () => {
  const context = {
    steps: 2,
    points: [],
    peak: 0,
    compactions: [{ t: 50, before: null, after: null, trigger: "" }],
    misses: [{ t: 120, read: 10, why: "" }],
    marks_more: 0,
  };
  const turns = /** @type {any} */ ([
    { n: 1, start: 0 },
    { n: 2, start: 100 },
  ]);
  const told = {
    switches: [{ i: 4, t: 60, kind: /** @type {const} */ ("mode"), to: "plan", was: "default" }],
    api_errors: [{ i: 9, t: 110, error: "overloaded", retry: 1, retries: 10 }],
  };
  const marks = contextMarks(context, turns, told);
  assert.deepEqual(
    marks.map((mark) => [mark.t, mark.kind]),
    [
      [0, "turn"],
      [50, "compaction"],
      [60, "switch"],
      [100, "turn"],
      [110, "api"],
      [120, "miss"],
    ],
  );
  assert.equal(marks[3]?.label, "turn 2");
});

test("a switch says what it was where that is known, an error its retry where it led to one", () => {
  const one = { i: 0, t: 1, kind: /** @type {const} */ ("model"), to: "opus high", was: "" };
  assert.equal(switchSaid(one), "model opus high");
  assert.equal(switchSaid({ ...one, was: "sonnet" }), "model sonnet to opus high");
  const error = { i: 0, t: 1, error: "overloaded", retry: 2, retries: 10 };
  assert.equal(apiErrorSaid(error), "API error: overloaded, retry 2 of 10");
  assert.equal(apiErrorSaid({ ...error, error: "", retry: 0 }), "API error");
});

test("the tooltip of a time says the marks since the time before it", () => {
  const marks = [
    { t: 0, kind: "turn", label: "turn 1" },
    { t: 15, kind: "compaction", label: "compacted" },
    { t: 20, kind: "turn", label: "turn 2" },
  ];
  const times = [10, 20, 30];
  const labels = (index) => marksAt(marks, times, index).map((mark) => mark.label);
  assert.deepEqual(labels(0), ["turn 1"]);
  assert.deepEqual(labels(1), ["compacted", "turn 2"]);
  assert.deepEqual(labels(2), []);
  assert.deepEqual(labels(3), []);
});
