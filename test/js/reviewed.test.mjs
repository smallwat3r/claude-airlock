// A file of the review of a conversation as it is drawn
// (views/conversation/reviewed.js): its diff asked for again where the
// trace was made again since, and of a diff (components/diff.js), what is
// drawn again as its lines are picked. The page and fetch are stood in
// for.

import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import { drawing, found, hasClass, until } from "./drawing.mjs";
import { h, render } from "preact";
import { Diff } from "/assets/js/components/diff.js";
import { FileReview } from "/assets/js/views/conversation/reviewed.js";

/** @import { ReviewFile, ReviewHunk, WholeReview } from "../../claude_airlock/dashboard/static/assets/js/types" */

const { fetch } = globalThis;
afterEach(() => {
  globalThis.fetch = fetch;
});

// Whatever is watched for is in view
class InView {
  /** @param {(entries: { isIntersecting: boolean }[]) => void} seen */
  constructor(seen) {
    this.seen = seen;
  }

  observe() {
    this.seen([{ isIntersecting: true }]);
  }

  disconnect() {}
}
Object.assign(globalThis, { IntersectionObserver: InView });

/**
 * @param {number} at
 * @returns {ReviewHunk}
 */
const hunkAt = (at) => ({ old: at, new: at, lines: [" a", "-b", "+c", " d"], by: [0] });

/** @type {ReviewFile} */
const FILE = Object.freeze({
  place: 3,
  path: "/p/a.py",
  outside: false,
  became: "modified",
  added: 1,
  removed: 1,
  changes: 1,
  failed: 0,
  last: 0,
});
/** @type {WholeReview} */
const WHOLE = {
  ...FILE,
  parts: [{ rewritten: false, hunks: [hunkAt(7)] }],
  calls: {},
  unseen: 0,
  left_out: 0,
};

const page = () => /** @type {any} */ (document.createElement("div"));

test("a diff of a trace made again since is read again once the review is", async () => {
  /** @type {string[]} */
  const asked = [];
  globalThis.fetch = async (address) => {
    asked.push(String(address).replace(/^.*\?/, ""));
    return asked.length === 1
      ? new Response('{"error": "another trace", "made": 2}', { status: 409 })
      : new Response(JSON.stringify({ made: 2, file: WHOLE }));
  };
  const root = page();
  let stales = 0;
  /** @param {number} made */
  const draw = (made) =>
    render(
      h(FileReview, {
        // As each reading of the review gives it, whatever it says of it
        file: { ...FILE },
        comments: [],
        slug: "p-1",
        id: "c",
        root: "/p",
        turn: null,
        made,
        split: false,
        scope: "p-1 c",
        stale: () => {
          stales += 1;
        },
      }),
      root,
    );
  draw(1);
  await until(() => stales === 1, "the review asked for again");
  assert.equal(found(root, (one) => hasClass(one, "dline")).length, 0);
  assert.match(root.textContent, /reading the diff/);
  draw(2);
  await until(() => found(root, (one) => hasClass(one, "dline")).length === 4, "the diff");
  assert.deepEqual(asked, ["made=1", "made=2"]);
  render(null, root);
});

test("only the lines picked are drawn again, and their hunk", async () => {
  const { root, drawn, restart, end } = drawing();
  const parts = [{ rewritten: false, hunks: [hunkAt(1), hunkAt(20)] }];
  const shown = {
    parts,
    path: "a.py",
    split: false,
    noteOf: () => null,
    saidOf: () => null,
    more: false,
    onPick: () => {},
    under: new Map(),
  };
  const lines = () => found(root, (one) => hasClass(one, "dline--picked")).length;
  /** @param {number | null} to */
  const draw = (to) => {
    const picked = to === null ? null : { side: null, from: 1, to };
    render(
      h(Diff, { ...shown, chosen: picked && { part: 0, hunk: 1, picked } }),
      /** @type {any} */ (root),
    );
  };
  try {
    draw(null);
    assert.deepEqual([drawn.get("HunkDrawn"), drawn.get("LineDrawn")], [2, 8]);
    restart();
    draw(1);
    assert.deepEqual([drawn.get("HunkDrawn"), drawn.get("LineDrawn"), lines()], [1, 1, 1]);
    restart();
    draw(3);
    assert.deepEqual([drawn.get("HunkDrawn"), drawn.get("LineDrawn"), lines()], [1, 2, 3]);
  } finally {
    end();
    render(null, /** @type {any} */ (root));
  }
});
