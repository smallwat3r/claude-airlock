// What the pages share of the DOM (dom.js): which row a key moves to.

import assert from "node:assert/strict";
import { test } from "node:test";
import { nextFitting } from "/assets/js/dom.js";

// Rows 1 and 4 of 6 fit
const fits = (/** @type {number} */ at) => at === 1 || at === 4;

test("the next row that fits is after the one given, the one before it a step back", () => {
  assert.equal(nextFitting(6, 1, 1, fits), 4);
  assert.equal(nextFitting(6, 4, -1, fits), 1);
  assert.equal(nextFitting(6, 2, 1, fits), 4);
  assert.equal(nextFitting(6, 2, -1, fits), 1);
});

test("from no row, the first that fits or the last", () => {
  assert.equal(nextFitting(6, -1, 1, fits), 1);
  assert.equal(nextFitting(6, -1, -1, fits), 4);
});

test("past the last that fits, or of no row that does, none", () => {
  assert.equal(nextFitting(6, 4, 1, fits), -1);
  assert.equal(nextFitting(6, 1, -1, fits), -1);
  assert.equal(nextFitting(0, -1, 1, fits), -1);
  assert.equal(
    nextFitting(3, -1, 1, () => false),
    -1,
  );
});
