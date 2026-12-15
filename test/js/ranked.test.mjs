// The bars of a list (RankedBars of components/chart.js): each figure has
// the room of the widest of the whole list, those not shown yet included,
// for every bar to be as long as the others, its lines side by side each a
// grid of their own, and from one page of it to the next. Drawn in node's
// stand-in for a page (drawing.mjs).

import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { h, render } from "preact";
import { RankedBars } from "/assets/js/components/chart.js";
import { drawing, found, hasClass } from "./drawing.mjs";

/** @type {ReturnType<typeof drawing>} */
let page;
beforeEach(() => {
  page = drawing();
});
afterEach(() => {
  render(null, page.root);
  page.end();
});

/**
 * The list drawn of items of these values, the first most shown
 * @param {number[]} values
 * @param {number} most
 */
function listOf(values, most) {
  const items = values.map((value, at) => ({ name: `program${at}`, value }));
  render(h(RankedBars, { items, label: "programs run", most, columns: true }), page.root);
  const [list] = found(page.root, (element) => hasClass(element, "ranked"));
  assert.ok(list);
  return list;
}

test("every figure has the room of the widest of the list, one not shown too", () => {
  const list = listOf([12_000, 40, 7, 1_234], 2);
  assert.equal(found(list, (element) => hasClass(element, "ranked__item")).length, 2);
  assert.equal(list.style.getPropertyValue("--ranked-figure"), "5ch");
});

test("a list of short figures gives them the room of the widest", () => {
  assert.equal(listOf([7, 3, 1], 8).style.getPropertyValue("--ranked-figure"), "1ch");
});
