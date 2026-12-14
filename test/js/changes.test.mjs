// What the page says of the files a conversation changed
// (views/conversation/changes.js): which lines of a call's event say what it changed
// and what each is, the lines added and removed, and how a call ended.

import assert from "node:assert/strict";
import { test } from "node:test";
import { diffKind } from "/assets/js/components/events.js";
import { changedLines, endedSaid, linesSaid } from "/assets/js/views/conversation/changes.js";

test("a line of a diff is a hunk's head, a line added or removed, or none of them", () => {
  assert.equal(diffKind("diff: @@ -1,2 +1,9 @@"), "hunk");
  assert.equal(diffKind("diff: +        verdict = 1"), "added");
  assert.equal(diffKind("diff: -old"), "removed");
  assert.equal(diffKind("diff:          same"), null);
  assert.equal(diffKind("file: /p/a.py"), null);
  assert.equal(diffKind("out: +not a diff"), null);
});

test("what a call changed is the lines of its diff or of what it put in the file", () => {
  const lines = [
    "file: /p/a.py",
    "diff: @@ -1 +1,2 @@",
    "diff:      same",
    "diff: +    added",
    "arg replace_all: false",
    "result: ok, 0.1s",
  ];
  assert.deepEqual(changedLines(lines), [
    { text: "@@ -1 +1,2 @@", kind: "hunk" },
    { text: "     same", kind: null },
    { text: "+    added", kind: "added" },
  ]);
  assert.deepEqual(changedLines(["file: /p/b.py (2 lines)", "content: one", "content: "]), [
    { text: "one", kind: null },
    { text: "", kind: null },
  ]);
  assert.deepEqual(changedLines(["result: ok"]), []);
});

test("the lines changed are said as a diff's stat, a write's alone by what it added", () => {
  assert.equal(linesSaid({ added: 1200, removed: 3 }), "+1,200 -3");
  assert.equal(linesSaid({ added: 31, removed: 0 }), "+31");
});

test("a change ended ok, failed, or runs still", () => {
  const change = { i: 1, link: "1", t: 0, turn: 1, tool: "Edit", why: "", added: 0, removed: 0 };
  assert.equal(endedSaid({ ...change, failed: false }), "ok");
  assert.equal(endedSaid({ ...change, failed: true }), "failed");
  assert.equal(endedSaid({ ...change, failed: null }), "running");
});
