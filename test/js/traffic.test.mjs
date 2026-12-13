// What the page draws of what was carried to a place over time
// (components/traffic.js): a block for each bucket, when they start and
// end, and what a block stands for.

import assert from "node:assert/strict";
import { test } from "node:test";
import * as fmt from "/assets/js/format.js";
import { blocksOf, endsOf, keyOf, scaleOf } from "/assets/js/components/traffic.js";

// Dec 11, 2026, 19:45 on the clock of the tests
const START = Date.UTC(2026, 11, 11, 19, 45) / 1000;
const HOUR = 3600;

test("each bucket is a block as high as its level, none for nothing carried", () => {
  assert.equal(blocksOf([0, 1, 2, 3, 4, 5, 6, 7, 8]), " ▁▂▃▄▅▆▇█");
  // A level the server never says is drawn at the nearest it does
  assert.equal(blocksOf([-1, 9]), " █");
});

test("the key says how long a block is and what the tallest counts", () => {
  const traffic = { levels: [8], most: 2048, by: "bytes", seconds: 150, start: START };
  assert.equal(keyOf(traffic), "each block is 2m30s, the tallest 2 kB sent and received");
  assert.equal(
    keyOf({ ...traffic, by: "connections", most: 3 }),
    "each block is 2m30s, the tallest 3 connections",
  );
  assert.equal(keyOf({ ...traffic, seconds: 0 }), "all at one time, 2 kB sent and received");
});

test("a drawing of one day starts and ends at times of it, one of more with their days", () => {
  const levels = Array(24).fill(1);
  const day = { levels, most: 1, by: "bytes", seconds: 150, start: START };
  assert.deepEqual(endsOf(day), [fmt.time(START), fmt.time(START + HOUR)]);
  const days = { ...day, seconds: 2 * HOUR };
  const end = START + 48 * HOUR;
  assert.deepEqual(endsOf(days), [
    fmt.timeAmong(START, START, end),
    fmt.timeAmong(end, START, end),
  ]);
  assert.notEqual(endsOf(days)[0], fmt.time(START));
});

test("its title says from when to when, and its key", () => {
  const traffic = {
    levels: Array(24).fill(1),
    most: 2048,
    by: "bytes",
    seconds: 150,
    start: START,
  };
  assert.equal(
    scaleOf(traffic),
    `${fmt.time(START)} to ${fmt.time(START + HOUR)}: each block is 2m30s, the tallest 2 kB sent and received`,
  );
  assert.equal(
    scaleOf({ ...traffic, seconds: 0 }),
    `${fmt.time(START)}: all at one time, 2 kB sent and received`,
  );
});
