// What the page draws of what was carried to a place over time
// (components/traffic.js): a block for each bucket, and its scale said.

import assert from "node:assert/strict";
import { test } from "node:test";
import { blocksOf, scaleOf } from "/assets/js/components/traffic.js";

test("each bucket is a block as high as its level, none for nothing carried", () => {
  assert.equal(blocksOf([0, 1, 2, 3, 4, 5, 6, 7, 8]), " ▁▂▃▄▅▆▇█");
  // A level the server never says is drawn at the nearest it does
  assert.equal(blocksOf([-1, 9]), " █");
});

test("the scale says how long a bucket is and the most carried in one", () => {
  const traffic = { levels: [8], most: 2048, by: "bytes", seconds: 150 };
  assert.equal(scaleOf(traffic), "over time, a bucket is 2m30s, the most in one 2 kB");
  assert.equal(
    scaleOf({ ...traffic, by: "connections", most: 3 }),
    "over time, a bucket is 2m30s, the most in one 3 connections",
  );
  assert.equal(scaleOf({ ...traffic, seconds: 0 }), "all at one time: 2 kB");
});
