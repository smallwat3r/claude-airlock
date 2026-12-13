// What the page says of the turns of a conversation (views/turns.js):
// where their time went, how long the bar of each is, what the card of
// their tab says, and what the chart of the context marks across it
// (marksAt of components/chart.js).

import assert from "node:assert/strict";
import { test } from "node:test";
import { marksAt } from "/assets/js/components/chart.js";
import { NONE } from "/assets/js/format.js";
import {
  byToolSaid,
  compactionSaid,
  contextMarks,
  lineShown,
  missSaid,
  shareOf,
  splitOf,
  timeSaid,
  turnsCard,
} from "/assets/js/views/turns.js";

test("a turn's bar is as long against the longest, the model's share of it first", () => {
  assert.deepEqual(splitOf({ took: 20, model: 5 }, 40), { width: 50, model: 25 });
  assert.deepEqual(splitOf({ took: 40, model: 40 }, 40), { width: 100, model: 100 });
  // A turn that took no time, or turns none of which did
  assert.deepEqual(splitOf({ took: 0, model: 0 }, 40), { width: 0, model: 0 });
  assert.deepEqual(splitOf({ took: 0, model: 0 }, 0), { width: 0, model: 0 });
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

test("the chart marks where each turn started, the compactions and misses, in order", () => {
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
  const marks = contextMarks(context, turns);
  assert.deepEqual(
    marks.map((mark) => [mark.t, mark.kind]),
    [
      [0, "turn"],
      [50, "compaction"],
      [100, "turn"],
      [120, "miss"],
    ],
  );
  assert.equal(marks[2]?.label, "turn 2");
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
