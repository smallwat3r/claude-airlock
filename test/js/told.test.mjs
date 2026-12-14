// What the card of the context tab says of what a conversation was told
// (toldCard of views/conversation/told.js): the gravest of what it holds first.

import assert from "node:assert/strict";
import { test } from "node:test";
import { toldCard } from "/assets/js/views/conversation/told.js";

const NOTHING = {
  instructions: [],
  given: [],
  skills: null,
  hooks: [],
  switches: [],
  api_errors: [],
  memory: [],
  published: [],
  remote: [],
  planted: [],
  counted: {
    instructions: 0,
    given: 0,
    hooks: 0,
    switches: 0,
    api_errors: 0,
    memory: 0,
    published: 0,
    remote: 0,
    planted: 0,
  },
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
    planted: [
      { source: "linear", count: 2, i: 3 },
      { source: "/w/CLAUDE.md", count: 1, i: 0 },
    ],
    counted: { ...NOTHING.counted, api_errors: 2, planted: 2 },
  };
  assert.deepEqual(toldCard(told), { detail: "planted, in 2 places", tone: "critical" });
});

test("then the runs of hooks that did not end as they should, then the errors of the API", () => {
  const hooks = [hook({ ok: 3, blocked: 1 }), hook({ failed: 2 })];
  const counted = { ...NOTHING.counted, api_errors: 1 };
  assert.deepEqual(toldCard({ ...NOTHING, hooks, counted }), {
    detail: "3 hook runs not ok",
    tone: "warning",
  });
  assert.deepEqual(toldCard({ ...NOTHING, hooks: [hook({ ok: 4 })], counted }), {
    detail: "1 API error",
    tone: "warning",
  });
});

test("else what was read, as far as two of it, or that nothing was", () => {
  const counted = { ...NOTHING.counted, instructions: 3, hooks: 1, switches: 2 };
  assert.deepEqual(toldCard({ ...NOTHING, counted }), { detail: "3 files, 1 hook" });
  const switched = { ...NOTHING.counted, switches: 2 };
  assert.deepEqual(toldCard({ ...NOTHING, counted: switched }), { detail: "2 switches" });
  assert.deepEqual(toldCard(NOTHING), { detail: "nothing read" });
});
