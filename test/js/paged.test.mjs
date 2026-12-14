// The pages of a list (components/pager.js, components/paged.js): which
// are named under it as one is turned to, and how many rows it says it has.

import assert from "node:assert/strict";
import { test } from "node:test";
import { listCount } from "/assets/js/components/paged.js";
import { pageSpan, pagesOf } from "/assets/js/components/pager.js";

test("rows make as many pages as they fill, one of none", () => {
  assert.equal(pagesOf(0, 50), 1);
  assert.equal(pagesOf(50, 50), 1);
  assert.equal(pagesOf(51, 50), 2);
  assert.equal(pagesOf(873, 50), 18);
});

test("a few pages are all named", () => {
  assert.deepEqual(pageSpan(1, 1), [1]);
  assert.deepEqual(pageSpan(3, 7), [1, 2, 3, 4, 5, 6, 7]);
});

test("of more, the first, the last and those around the one shown", () => {
  assert.deepEqual(pageSpan(1, 18), [1, 2, 3, 4, 5, null, 18]);
  assert.deepEqual(pageSpan(4, 18), [1, 2, 3, 4, 5, null, 18]);
  assert.deepEqual(pageSpan(5, 18), [1, null, 4, 5, 6, null, 18]);
  assert.deepEqual(pageSpan(14, 18), [1, null, 13, 14, 15, null, 18]);
  assert.deepEqual(pageSpan(15, 18), [1, null, 14, 15, 16, 17, 18]);
  assert.deepEqual(pageSpan(18, 18), [1, null, 14, 15, 16, 17, 18]);
});

test("as many named whichever is shown, and a gap for two pages or more", () => {
  for (const last of [8, 9, 18, 400]) {
    for (let at = 1; at <= last; at += 1) {
      const span = pageSpan(at, last);
      assert.equal(span.length, 7, `${at} of ${last}`);
      assert.ok(span.includes(at), `${at} of ${last}`);
      span.forEach((one, place) => {
        if (one !== null) return;
        const before = span[place - 1];
        const after = span[place + 1];
        assert.ok(typeof before === "number" && typeof after === "number");
        assert.ok(after - before > 2, `${at} of ${last}: ${span}`);
      });
    }
  }
});

test("a page past the last is shown as the last", () => {
  assert.deepEqual(pageSpan(30, 18), pageSpan(18, 18));
});

test("a list says how many rows it has, and of how many of a query", () => {
  assert.equal(listCount(873, 873, "place"), "873 places");
  assert.equal(listCount(1, 1204, "session"), "1 session, of 1,204");
  assert.equal(listCount(12, 40), "12, of 40");
});
