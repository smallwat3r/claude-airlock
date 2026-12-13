// What the pages share of the DOM (dom.js): which row a key moves to, and
// where the wheel over a box that scrolls within goes on to the page.

import assert from "node:assert/strict";
import { test } from "node:test";
import { hasRoom, keyStep, nextFitting, pageWheel, stepped, wheelPixels } from "/assets/js/dom.js";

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

test("the arrows step one item, Home and End to either end, other keys none", () => {
  assert.equal(keyStep("ArrowRight"), 1);
  assert.equal(keyStep("ArrowLeft"), -1);
  assert.equal(keyStep("Home"), -Infinity);
  assert.equal(keyStep("End"), Infinity);
  assert.equal(keyStep("a"), null);
  assert.equal(keyStep("toString"), null);
});

test("a step goes on from an item, from none to the first or the last, never past either end", () => {
  assert.equal(stepped(5, 2, 1), 3);
  assert.equal(stepped(5, 2, -1), 1);
  assert.equal(stepped(5, 4, 1), 4);
  assert.equal(stepped(5, 0, -1), 0);
  assert.equal(stepped(5, -1, 1), 0);
  assert.equal(stepped(5, -1, -1), 4);
  assert.equal(stepped(5, -1, Infinity), 4);
  assert.equal(stepped(5, 3, -Infinity), 0);
});

// Boxes as the wheel finds them: how far each is scrolled, how high it
// shows and how high what it holds is, and its overflow
globalThis.getComputedStyle = (/** @type {any} */ box) => ({
  overflowY: box.overflowY ?? "visible",
});
globalThis.window = { innerHeight: 800 };

/**
 * @param {number} scrollTop
 * @param {Partial<{ clientHeight: number, scrollHeight: number, overflowY: string, parentElement: any }>} [rest]
 */
const box = (scrollTop, rest = {}) =>
  /** @type {any} */ ({
    scrollTop,
    clientHeight: 500,
    scrollHeight: 2000,
    parentElement: null,
    ...rest,
  });

/**
 * @param {any} target
 * @param {number} deltaY
 * @param {Partial<WheelEvent>} [rest]
 */
const wheel = (target, deltaY, rest = {}) =>
  /** @type {WheelEvent} */ (
    /** @type {unknown} */ ({ target, deltaY, deltaX: 0, deltaMode: 0, ctrlKey: false, ...rest })
  );

test("a box has room up off its top and down short of its end", () => {
  assert.equal(hasRoom(box(0), -100), false);
  assert.equal(hasRoom(box(10), -100), true);
  assert.equal(hasRoom(box(1500), 100), false);
  assert.equal(hasRoom(box(1499.5), 100), false);
  assert.equal(hasRoom(box(1400), 100), true);
});

test("a wheel's steps are pixels, whether it gives them in lines or pages", () => {
  assert.equal(wheelPixels(wheel(null, -120)), -120);
  assert.equal(wheelPixels(wheel(null, 3, { deltaMode: 1 })), 60);
  assert.equal(wheelPixels(wheel(null, -1, { deltaMode: 2 })), -800);
});

test("the wheel over a box at its top goes on to the page, and the box scrolls while it can", () => {
  const page = box(143);
  const panel = box(0, { overflowY: "auto" });
  const row = box(0, { clientHeight: 20, scrollHeight: 20, parentElement: panel });
  assert.equal(pageWheel(wheel(row, -100), panel, page), -100);
  panel.scrollTop = 300;
  assert.equal(pageWheel(wheel(row, -100), panel, page), null);
  // Down, at its end
  panel.scrollTop = 1500;
  page.scrollTop = 0;
  assert.equal(pageWheel(wheel(row, 100), panel, page), 100);
});

test("a box under the pointer with room scrolls first, one that is only cut does not", () => {
  const page = box(143);
  const panel = box(0, { overflowY: "auto" });
  const code = box(200, { overflowY: "auto", parentElement: panel });
  const line = box(0, { clientHeight: 20, scrollHeight: 20, parentElement: code });
  assert.equal(pageWheel(wheel(line, -100), panel, page), null);
  code.overflowY = "hidden";
  assert.equal(pageWheel(wheel(line, -100), panel, page), -100);
});

test("the page is left to the browser where it has no room, the box does not scroll within, or the wheel goes across or zooms", () => {
  const panel = box(0, { overflowY: "auto" });
  assert.equal(pageWheel(wheel(panel, -100), panel, box(0)), null);
  assert.equal(pageWheel(wheel(panel, -100), panel, null), null);
  assert.equal(pageWheel(wheel(panel, -100), box(0), box(143)), null);
  assert.equal(pageWheel(wheel(panel, -10, { deltaX: 40 }), panel, box(143)), null);
  assert.equal(pageWheel(wheel(panel, -100, { ctrlKey: true }), panel, box(143)), null);
  assert.equal(pageWheel(wheel(panel, 0), panel, box(143)), null);
});
