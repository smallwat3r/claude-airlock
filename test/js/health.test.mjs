// The charts of a session's health (LineChart of components/chart.js): of
// one that runs, followed, the time runs on to now by the dashboard's
// clock past the latest sample, as the timeline does, otherwise it ends at
// the latest sample. Drawn in node's stand-in for a page (drawing.mjs).

import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { h, render } from "preact";
import { now } from "/assets/js/clock.js";
import { LineChart } from "/assets/js/components/chart.js";
import { drawing, found, hasClass } from "./drawing.mjs";

/** @type {ReturnType<typeof drawing>} */
let page;
const was = now.value;
beforeEach(() => {
  page = drawing();
});
afterEach(() => {
  render(null, page.root);
  page.end();
  now.value = was;
});

// Where the plot of a chart drawn before it is measured starts and ends,
// see MARGIN and FIRST_WIDTH of chart.js
const LEFT = 44;
const RIGHT = 600 - 8;

/**
 * Where the dot at the end of a chart's line is across it, of samples
 * from 0 to 100 drawn with the clock at 200
 * @param {boolean} runsOn
 */
function endOf(runsOn) {
  now.value = 200;
  const series = [
    {
      name: "used",
      values: /** @type {[number, number][]} */ ([
        [0, 1],
        [50, 3],
        [100, 2],
      ]),
    },
  ];
  render(h(LineChart, { title: "memory", series, runsOn }), page.root);
  const [end] = found(page.root, (element) => hasClass(element, "chart__end"));
  assert.ok(end);
  return Number(end.getAttribute("cx"));
}

test("the time of a chart ends at its latest sample", () => {
  assert.equal(endOf(false), RIGHT);
});

test("of a session that runs, the time of a chart runs on to now past its latest sample", () => {
  assert.equal(endOf(true), LEFT + (RIGHT - LEFT) / 2);
});
