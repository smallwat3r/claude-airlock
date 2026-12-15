// The health of a session over time. Its charts (LineChart of
// components/chart.js): of one that runs, followed, the time runs on to
// now by the dashboard's clock past the latest sample, as the timeline
// does, otherwise it ends at the latest sample. A conversation's (useHealth
// of views/conversation/live.js): as its trace has it, then the newer
// samples the stream says while it is followed, which alone draw the page
// again, and what the stream said held still once it is not. Drawn in
// node's stand-in for a page (drawing.mjs).

import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { h, render } from "preact";
import { now } from "/assets/js/clock.js";
import { LineChart } from "/assets/js/components/chart.js";
import * as store from "/assets/js/store.js";
import { useHealth } from "/assets/js/views/conversation/live.js";
import { drawing, found, hasClass, until } from "./drawing.mjs";

/** @type {ReturnType<typeof drawing>} */
let page;
const clock = now.value;
beforeEach(() => {
  page = drawing();
});
afterEach(() => {
  render(null, page.root);
  page.end();
  now.value = clock;
  store.runs.value = null;
});

// A while for what a change of a signal draws again to be drawn
const settled = () => new Promise((resolve) => setTimeout(resolve, 20));

/**
 * A chart of samples from 0 to 100 drawn with the clock at 200, and where
 * across it the dot at the end of its line is, as a share of its plot
 * @param {boolean} runsOn
 */
function chartOf(runsOn) {
  now.value = 200;
  const values = /** @type {[number, number][]} */ ([
    [0, 1],
    [50, 3],
    [100, 2],
  ]);
  render(h(LineChart, { title: "memory", series: [{ name: "used", values }], runsOn }), page.root);
  const [grid] = found(page.root, (element) => hasClass(element, "chart__grid"));
  assert.ok(grid);
  const left = Number(grid.getAttribute("x1"));
  const right = Number(grid.getAttribute("x2"));
  return () => {
    const [end] = found(page.root, (element) => hasClass(element, "chart__end"));
    assert.ok(end);
    return (Number(end.getAttribute("cx")) - left) / (right - left);
  };
}

test("the time of a chart ends at its latest sample, the clock as it may", async () => {
  const endAt = chartOf(false);
  assert.equal(endAt(), 1);
  now.value = 300;
  await settled();
  assert.equal(endAt(), 1);
});

test("of a session that runs, the time of a chart runs on to now past its latest sample", async () => {
  const endAt = chartOf(true);
  assert.equal(endAt(), 1 / 2);
  now.value = 300;
  await until(() => Math.abs(endAt() - 1 / 3) < 0.01, "the time run on to the clock");
});

/**
 * A sample of a session's health
 * @param {number} t
 */
const point = (t) => ({ t, memory: 1, cpu: 1 });

/**
 * The stream saying that the session of conversation c runs, with these
 * samples of its health and its latest event
 * @param {number[]} times
 * @param {string} [latest]
 */
function streamSays(times, latest = "") {
  store.runs.value = /** @type {never} */ ({
    runs: [
      {
        id: "r",
        status: "running",
        conversation: { id: "c" },
        live: { health: times.map(point), latest },
      },
    ],
  });
}

// A trace of conversation c of two samples
const trace = /** @type {never} */ ({
  id: "c",
  tally: { health: { points: [point(10), point(20)], samples: 2, out_of_memory: 0 } },
});

/**
 * The times of the samples of the health of conversation c, as a page
 * that follows it or not shows them
 * @param {{ follow: boolean }} props
 */
function Health({ follow }) {
  return h(
    "p",
    null,
    useHealth(trace, follow)
      .map((one) => one.t)
      .join(","),
  );
}

test("followed, a conversation's health is its trace's then what the stream said since", async () => {
  streamSays([10, 20, 30]);
  render(h(Health, { follow: true }), page.root);
  assert.equal(page.root.textContent, "10,20,30");
  streamSays([10, 20, 30, 40]);
  await until(() => page.root.textContent === "10,20,30,40", "the newer sample");
});

test("followed, a conversation's health is drawn again for a newer sample alone", async () => {
  streamSays([10, 20, 30]);
  render(h(Health, { follow: true }), page.root);
  page.restart();
  streamSays([10, 20, 30], "an event of its session");
  await settled();
  assert.equal(page.drawn.get("Health") ?? 0, 0);
});

test("not followed, a conversation's health holds still with what the stream had said", async () => {
  streamSays([10, 20, 30]);
  render(h(Health, { follow: true }), page.root);
  render(h(Health, { follow: false }), page.root);
  streamSays([10, 20, 30, 40]);
  await settled();
  assert.equal(page.root.textContent, "10,20,30");
});
