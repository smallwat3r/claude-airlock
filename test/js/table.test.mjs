// The tables of the pages as they are drawn (components/table.js): how
// many of their rows show at first, and what a row opens on.

import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { render } from "preact";
import { firstRows } from "/assets/js/components/table.js";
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
 * A table of so many rows drawn by its first five, its rows and its button
 * @param {number} count
 */
function firstFive(count) {
  const rows = Array.from({ length: count }, (_, at) => ({ id: `row ${at}` }));
  render(
    firstRows(
      {
        rows,
        rowKey: (row) => row.id,
        columns: [{ id: "id", label: "id", cell: (row) => row.id }],
        detail: (row) => `all of ${row.id}`,
      },
      5,
    ),
    page.root,
  );
  return {
    rows: found(page.root, (one) => one.getAttribute("data-key") !== null).length,
    button: page.root.textContent.includes("show all"),
  };
}

const opened = () => found(page.root, (one) => hasClass(one, "row-detail__body"));

test("a table hides no fewer rows than the button that shows them takes", () => {
  assert.deepEqual(firstFive(5), { rows: 5, button: false });
  assert.deepEqual(firstFive(7), { rows: 7, button: false });
  assert.deepEqual(firstFive(8), { rows: 5, button: true });
});

test("a row opens on a row of its own under it", async () => {
  firstFive(3);
  assert.equal(opened().length, 0);
  found(page.root, (one) => hasClass(one, "row-toggle"))[0]?.click();
  await until(() => opened().length === 1, "the row to open");
  assert.match(opened()[0]?.textContent ?? "", /^all of row \d$/);
});
