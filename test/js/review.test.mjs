// What the page says of the files a conversation changed
// (views/conversation/review.js): their tree, those shown, the bar of the
// lines of each, and what is said over a part of a diff and of what no
// diff has. And what kind each line of a diff in an event is.

import assert from "node:assert/strict";
import { test } from "node:test";
import { diffKind } from "/assets/js/components/events.js";
import { treeRows } from "/assets/js/components/tree.js";
import { linesSaid } from "/assets/js/format.js";
import { filesShown, reviewRows } from "/assets/js/views/conversation/review.js";
import { missingSaid, partNote, statSigns } from "/assets/js/views/conversation/reviewed.js";

/** @import { ReviewFile, WholeReview } from "/assets/js/types" */

/**
 * @param {string} path
 * @param {Partial<WholeReview>} [more]
 * @returns {WholeReview}
 */
const fileOf = (path, more = {}) => ({
  place: 0,
  path,
  outside: false,
  became: "modified",
  added: 1,
  removed: 0,
  changes: 1,
  failed: 0,
  last: 0,
  parts: [],
  calls: {},
  unseen: 0,
  left_out: 0,
  ...more,
});

test("a line of a diff is a hunk's head, a line added or removed, or none of them", () => {
  assert.equal(diffKind("diff: @@ -1,2 +1,9 @@"), "hunk");
  assert.equal(diffKind("diff: +        verdict = 1"), "added");
  assert.equal(diffKind("diff: -old"), "removed");
  assert.equal(diffKind("diff:          same"), null);
  assert.equal(diffKind("file: /p/a.py"), null);
  assert.equal(diffKind("out: +not a diff"), null);
});

test("the lines changed are said as a diff's stat, those removed where there are any", () => {
  assert.equal(linesSaid({ added: 1200, removed: 3 }), "+1,200 -3");
  assert.equal(linesSaid({ added: 31, removed: 0 }), "+31");
});

test("a tree has directories first, by name, one that holds one alone with it", () => {
  const paths = ["src/app/z.py", "src/app/a10.py", "src/app/a9.py", "README.md", "src/app/io/x.py"];
  const rows = treeRows(paths, (path) => path);
  assert.deepEqual(
    rows.map(({ depth, name, path, item }) => [depth, name, path, item !== null]),
    [
      [0, "src/app", "src/app", false],
      [1, "io", "src/app/io", false],
      [2, "x.py", "src/app/io/x.py", true],
      [1, "a9.py", "src/app/a9.py", true],
      [1, "a10.py", "src/app/a10.py", true],
      [1, "z.py", "src/app/z.py", true],
      [0, "README.md", "README.md", true],
    ],
  );
  const [root] = treeRows(["/tmp/x/a"], (path) => path);
  assert.deepEqual([root?.name, root?.path], ["/tmp/x", "/tmp/x"]);
});

test("the files outside the project are apart from its own", () => {
  const { inside, outside } = reviewRows(
    [fileOf("/tmp/x", { outside: true }), fileOf("/p/a.py")],
    "/p",
  );
  assert.deepEqual(
    [inside, outside].map((rows) => rows.flatMap(({ item }) => (item ? [item.path] : []))),
    [["/p/a.py"], ["/tmp/x"]],
  );
});

test("the files shown are those whose path holds every word typed, among those chosen", () => {
  const files = ["src/Queue.py", "src/api.py", "test/queue.py"].map((path) => fileOf(path));
  const paths = (/** @type {ReviewFile[]} */ some) => some.map((file) => file.path);
  assert.deepEqual(paths(filesShown(files, "", null, "")), paths(files));
  assert.deepEqual(paths(filesShown(files, "", null, " queue src")), ["src/Queue.py"]);
  const chosen = { key: "", has: (/** @type {ReviewFile} */ file) => file === files[2] };
  assert.deepEqual(paths(filesShown(files, "", chosen, "queue")), ["test/queue.py"]);
});

test("the bar of a file has a sign at least of what was added and of what was removed", () => {
  assert.deepEqual(statSigns({ added: 900, removed: 1 }), { added: 4, removed: 1 });
  assert.deepEqual(statSigns({ added: 1, removed: 900 }), { added: 1, removed: 4 });
  assert.deepEqual(statSigns({ added: 2, removed: 0 }), { added: 2, removed: 0 });
  assert.deepEqual(statSigns({ added: 1, removed: 1 }), { added: 1, removed: 1 });
  assert.deepEqual(statSigns({ added: 0, removed: 0 }), { added: 0, removed: 0 });
});

test("a part says why it does not go on from the one before it", () => {
  const part = { rewritten: false, hunks: [] };
  assert.equal(partNote([part], 0), null);
  assert.match(partNote([part, part], 1) ?? "", /something else changed/);
  assert.match(partNote([{ ...part, rewritten: true }], 0) ?? "", /written whole/);
});

test("what no diff has is said, and why there is none", () => {
  const parts = [{ rewritten: false, hunks: [] }];
  assert.deepEqual(missingSaid(fileOf("a", { parts })), []);
  assert.match(missingSaid(fileOf("a", { parts, unseen: 2 })).join(), /^2 calls changed it/);
  assert.match(missingSaid(fileOf("a", { failed: 1 })).join(), /every call on it failed/);
  assert.match(missingSaid(fileOf("a")).join(), /nothing is left/);
});
