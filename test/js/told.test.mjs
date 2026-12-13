// What the card of the context tab says of what a conversation was told
// (toldCard of views/told.js): the gravest of what it holds first.

import assert from "node:assert/strict";
import { test } from "node:test";
import { toldCard } from "/assets/js/views/told.js";

const NOTHING = {
  instructions: [],
  given: [],
  skills: null,
  hooks: [],
  switches: [],
  switched: 0,
  api_errors: [],
  api_failed: 0,
  memory: [],
  published: [],
  remote: [],
  planted: [],
  counted: { instructions: 0, given: 0, hooks: 0, memory: 0, published: 0, planted: 0 },
};

/**
 * A hook of runs that ended so
 * @param {Record<string, number>} ended
 */
const hook = (ended) => ({
  event: "PostToolUse",
  name: "PostToolUse:Edit",
  named: "PostToolUse:Edit",
  command: "make lint",
  runs: Object.values(ended).reduce((sum, count) => sum + count, 0),
  ended,
  seconds: 1,
  last: 1,
});

test("the card says the signs of planted instructions before all else", () => {
  const told = {
    ...NOTHING,
    hooks: [hook({ failed: 1 })],
    api_failed: 2,
    planted: [
      { source: "linear", count: 2, i: 3 },
      { source: "/w/CLAUDE.md", count: 1, i: 0 },
    ],
    counted: { ...NOTHING.counted, planted: 2 },
  };
  assert.deepEqual(toldCard(told), { detail: "planted, in 2 places", tone: "critical" });
});

test("then the runs of hooks that did not end as they should, then the errors of the API", () => {
  const hooks = [hook({ ok: 3, blocked: 1 }), hook({ failed: 2 })];
  assert.deepEqual(toldCard({ ...NOTHING, hooks, api_failed: 1 }), {
    detail: "3 hook runs not ok",
    tone: "warning",
  });
  assert.deepEqual(toldCard({ ...NOTHING, hooks: [hook({ ok: 4 })], api_failed: 1 }), {
    detail: "1 API error",
    tone: "warning",
  });
});

test("else what was read, as far as two of it, or that nothing was", () => {
  const counted = { ...NOTHING.counted, instructions: 3, hooks: 1 };
  assert.deepEqual(toldCard({ ...NOTHING, counted, switched: 2 }), {
    detail: "3 files, 1 hook",
  });
  assert.deepEqual(toldCard({ ...NOTHING, switched: 2 }), { detail: "2 switches" });
  assert.deepEqual(toldCard(NOTHING), { detail: "nothing read" });
});
