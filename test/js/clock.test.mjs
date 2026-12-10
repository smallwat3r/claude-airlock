// The time the pages count from (clock.js): the dashboard's, told by when
// its answers were made, not the browser's, which over SSH from another
// machine is another clock.

import assert from "node:assert/strict";
import { test } from "node:test";
import { serverNow, toldAt } from "/assets/js/clock.js";
import * as fmt from "/assets/js/format.js";

// How far the dashboard's clock is taken to be ahead of the browser's
const ahead = () => Math.round(serverNow() - Date.now() / 1000);
const browser = () => Date.now() / 1000;

test("until an answer says otherwise the dashboard's clock is the browser's", () => {
  assert.equal(ahead(), 0);
});

test("an answer made a moment before it came is no difference of clocks", () => {
  toldAt(browser() - 3);
  toldAt(browser() - 0.02);
  toldAt(browser() + 1.5);
  assert.equal(serverNow() - Date.now() / 1000 < 0.001, true);
  assert.equal(ahead(), 0);
});

test("a browser two hours behind counts from the dashboard's time", () => {
  const started = browser() + 7200 - 24 * 60;
  toldAt(browser() + 7200);
  assert.equal(ahead(), 7200);
  // A session started 24 minutes ago by the dashboard's clock
  assert.equal(fmt.duration(serverNow() - started), "24m00s");
  assert.equal(fmt.ago(started, serverNow()), "24m ago");
});

test("an answer that took long to come does not set the clock back", () => {
  toldAt(browser() + 7200 - 40);
  assert.equal(ahead(), 7200);
});

test("what is no time tells nothing", () => {
  for (const at of [null, undefined, NaN, Infinity, "1796944209", {}]) toldAt(at);
  assert.equal(ahead(), 7200);
});

test("a clock that was set is followed once the answers of before are past", () => {
  // The browser's clock is put right: the latest answers all say so
  for (let answers = 0; answers < 10; answers += 1) toldAt(browser() - 0.5);
  assert.equal(ahead(), 0);
  // And a browser ahead of the dashboard counts back
  for (let answers = 0; answers < 10; answers += 1) toldAt(browser() - 600);
  assert.equal(ahead(), -600);
});
