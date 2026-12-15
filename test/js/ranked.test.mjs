// The bars of a list (RankedBars of components/chart.js): each figure has
// the room of the widest of the whole list, those not shown yet included,
// for every bar to be as long as the others, its lines side by side each a
// grid of their own, and from one page of it to the next. Paged, a page of
// a few at a time from the first, the last as long as the others. Drawn in
// node's stand-in for a page (drawing.mjs).

import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { h, render } from "preact";
import { RankedBars } from "/assets/js/components/chart.js";
import { drawing, found, hasClass, until } from "./drawing.mjs";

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
 * The list drawn of items of these values, the first most shown, its
 * lines side by side unless paged
 * @param {number[]} values
 * @param {number} most
 * @param {boolean} [paged]
 */
function listOf(values, most, paged = false) {
  const items = values.map((value, at) => ({ name: `program${at}`, value }));
  render(h(RankedBars, { items, label: "programs run", most, paged, columns: !paged }), page.root);
  const [list] = found(page.root, (element) => hasClass(element, "ranked"));
  assert.ok(list);
  return list;
}

/**
 * The lines of a list, those left blank as null
 * @param {import("./drawing.mjs").Element} list
 */
const linesOf = (list) =>
  found(list, (element) => hasClass(element, "ranked__item")).map((line) =>
    line.getAttribute("aria-hidden") === "true"
      ? null
      : (found(line, (element) => hasClass(element, "ranked__name"))[0]?.textContent ?? ""),
  );

/**
 * Turn a list's page by its button
 * @param {import("./drawing.mjs").Element} list
 * @param {"next" | "previous"} way
 */
function turn(list, way) {
  const [button] = found(list, (element) => element.getAttribute("data-turn") === way);
  assert.ok(button);
  button.click();
}

test("every figure has the room of the widest of the list, one not shown too", () => {
  const list = listOf([12_000, 40, 7, 1_234], 2);
  assert.equal(found(list, (element) => hasClass(element, "ranked__item")).length, 2);
  assert.equal(list.style.getPropertyValue("--ranked-figure"), "5ch");
});

test("a list of short figures gives them the room of the widest", () => {
  assert.equal(listOf([7, 3, 1], 8).style.getPropertyValue("--ranked-figure"), "1ch");
});

test("paged, a list shows a page at a time, the last as long as the others", async () => {
  const list = listOf(
    Array.from({ length: 23 }, (_, at) => 100 - at),
    10,
    true,
  );
  const page1 = Array.from({ length: 10 }, (_, at) => `program${at}`);
  assert.deepEqual(linesOf(list), page1);
  assert.equal(found(list, (element) => element.getAttribute("aria-expanded") !== null).length, 0);

  turn(list, "next");
  await until(() => linesOf(list)[0] === "program10", "the second page");
  turn(list, "next");
  await until(() => linesOf(list)[0] === "program20", "the last page");
  assert.deepEqual(linesOf(list), ["program20", "program21", "program22", ...Array(7).fill(null)]);

  turn(list, "previous");
  await until(() => linesOf(list)[0] === "program10", "the second page again");
  assert.equal(linesOf(list).length, 10);
  assert.ok(!linesOf(list).includes(null));
});

test("paged, a list of one page has no pages to turn nor lines left blank", () => {
  const list = listOf([5, 4, 3], 10, true);
  assert.deepEqual(linesOf(list), ["program0", "program1", "program2"]);
  assert.equal(found(list, (element) => element.getAttribute("data-turn") !== null).length, 0);
});

test("paged, a list that gets shorter shows its last page left, as long as the others", async () => {
  const values = (length) => Array.from({ length }, (_, at) => 100 - at);
  const list = listOf(values(23), 10, true);
  turn(list, "next");
  await until(() => linesOf(list)[0] === "program10", "the second page");
  turn(list, "next");
  await until(() => linesOf(list)[0] === "program20", "the last page");
  listOf(values(15), 10, true);
  await until(() => linesOf(list)[0] === "program10", "the last page left");
  assert.deepEqual(linesOf(list), [
    ...Array.from({ length: 5 }, (_, at) => `program${10 + at}`),
    ...Array(5).fill(null),
  ]);
  // A blank line has the cells of a line, for it to be as high at any width
  const [blank] = found(list, (element) => hasClass(element, "ranked__item--blank"));
  assert.ok(blank);
  assert.equal(blank.childNodes.length, 3);
});
