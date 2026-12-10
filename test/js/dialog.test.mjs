// A dialog (components/dialog.js): where Tab takes the focus in it, from
// wherever the focus is. Elements are stood in for by what they are
// compared by.

import assert from "node:assert/strict";
import { test } from "node:test";
import { tabTo } from "/assets/js/components/dialog.js";

const close = { name: "close" };
const input = { name: "input" };
const last = { name: "last" };
const text = { name: "a heading of the dialog" };
const behind = { name: "? keys, in the status line" };
const all = [close, input, last];
const box = {
  name: "the dialog",
  contains: (one) => [close, input, last, text, box].includes(one),
};

test("Tab goes round from the last to the first, and back from the first to the last", () => {
  assert.equal(tabTo(all, box, last, false), close);
  assert.equal(tabTo(all, box, close, true), last);
});

test("between the first and the last the browser takes the focus on by itself", () => {
  assert.equal(tabTo(all, box, input, false), null);
  assert.equal(tabTo(all, box, input, true), null);
  assert.equal(tabTo(all, box, close, false), null);
  assert.equal(tabTo(all, box, last, true), null);
});

test("from the dialog itself, where a click on its text leaves the focus, Tab goes into it", () => {
  assert.equal(tabTo(all, box, box, true), last);
  assert.equal(tabTo(all, box, box, false), close);
});

test("from what is behind the dialog, or from nowhere, Tab goes into it", () => {
  assert.equal(tabTo(all, box, behind, true), last);
  assert.equal(tabTo(all, box, behind, false), close);
  assert.equal(tabTo(all, box, null, false), close);
});

test("a dialog with nothing to take the focus keeps it itself", () => {
  assert.equal(tabTo([], box, behind, false), box);
  assert.equal(tabTo([], box, box, true), box);
});
