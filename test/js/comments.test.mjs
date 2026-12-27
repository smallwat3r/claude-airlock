// The comments of the reader on lines of code (comments.js), what a
// session is given of them (components/comments.js), and the text one
// page leaves for the terminal of another (drafts.js).

import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";
import {
  addComment,
  commentedOn,
  comments,
  linesNamed,
  markSent,
  placeOf,
  promptOf,
  removeComments,
  rewriteComment,
  scopeOf,
} from "/assets/js/comments.js";
import { pickedLines } from "/assets/js/hunks.js";
import { headingOf, sessionsFor } from "/assets/js/components/comments.js";
import { leaveDraft, takeDraft } from "/assets/js/drafts.js";

/** @import { Run } from "/assets/js/types" */

/** @type {Map<string, string>} */
const stored = new Map();
Object.defineProperty(globalThis, "localStorage", {
  value: {
    getItem: (/** @type {string} */ key) => stored.get(key) ?? null,
    setItem: (/** @type {string} */ key, /** @type {string} */ value) => stored.set(key, value),
    removeItem: (/** @type {string} */ key) => stored.delete(key),
  },
});

beforeEach(() => {
  stored.clear();
  comments.value = [];
});

const HUNK = {
  old: 10,
  new: 12,
  lines: [" a", "-b", "-c", "+d", "+e", " f"],
};

test("the lines picked are those between the first and the last, whichever came first", () => {
  assert.deepEqual(pickedLines(HUNK.lines, { side: null, from: 4, to: 1 }), [1, 2, 3, 4]);
  // Of one column, the lines it has
  assert.deepEqual(pickedLines(HUNK.lines, { side: "old", from: 0, to: 5 }), [0, 1, 2, 5]);
  assert.deepEqual(pickedLines(HUNK.lines, { side: "now", from: 1, to: 4 }), [3, 4]);
});

test("a comment is on the numbers of the file as it became, or as it was of lines removed", () => {
  assert.deepEqual(commentedOn(HUNK, { side: null, from: 1, to: 4 }), {
    old: false,
    from: 13,
    to: 14,
    lines: ["-b", "-c", "+d", "+e"],
  });
  assert.deepEqual(commentedOn(HUNK, { side: null, from: 1, to: 2 }), {
    old: true,
    from: 11,
    to: 12,
    lines: ["-b", "-c"],
  });
  const unplaced = commentedOn({ ...HUNK, old: null, new: null }, { side: null, from: 3, to: 3 });
  assert.deepEqual([unplaced.from, unplaced.to], [null, null]);
});

test("of many lines the first and the last are quoted", () => {
  const lines = Array.from({ length: 40 }, (_, at) => `+${at}`);
  const on = commentedOn({ old: 1, new: 1, lines }, { side: null, from: 0, to: 39 });
  assert.deepEqual([on.from, on.to, on.lines.length], [1, 40, 13]);
  assert.deepEqual([on.lines[0], on.lines[6], on.lines.at(-1)], ["+0", "", "+39"]);
});

test("a comment goes under the last of its lines, as long as the diff has it", () => {
  const part = { rewritten: false, hunks: [{ ...HUNK, by: [] }] };
  const on = commentedOn(HUNK, { side: null, from: 3, to: 4 });
  assert.deepEqual(placeOf([part], on), { part: 0, hunk: 0, at: 4 });
  // Its line moved, and is the only one alike
  const moved = { ...part, hunks: [{ ...HUNK, new: 90, by: [] }] };
  assert.deepEqual(placeOf([part, moved].slice(1), on), { part: 0, hunk: 0, at: 4 });
  // Two alike, neither where it was
  const twice = { ...part, hunks: [{ old: 1, new: 1, lines: ["+e", "+e"], by: [] }] };
  assert.equal(placeOf([twice], on), null);
  assert.equal(placeOf([], on), null);
  // A line removed is not the one there is now
  assert.equal(placeOf([part], { lines: ["-e"], old: true, to: 14 }), null);
});

test("comments are kept until removed, and written again are to be sent again", () => {
  const scope = scopeOf("api-1", "c-1");
  addComment({
    scope,
    path: "/p/a.py",
    text: "why",
    ...commentedOn(HUNK, { side: null, from: 3, to: 3 }),
  });
  const [one] = comments.value;
  assert.ok(one);
  assert.equal(one.sent, false);
  markSent([one.id]);
  assert.equal(comments.value[0]?.sent, true);
  rewriteComment(one.id, "why so");
  assert.deepEqual([comments.value[0]?.text, comments.value[0]?.sent], ["why so", false]);
  assert.deepEqual(JSON.parse(stored.get("airlock-comments") ?? ""), comments.value);
  removeComments([one.id]);
  assert.deepEqual(comments.value, []);
  assert.equal(stored.size, 0);
});

test("a prompt quotes the lines of each comment, and holds no key of a terminal", () => {
  const on = { from: 13, to: 14, old: false };
  const one = { id: "1", scope: "", path: "/p/a.py", sent: false, text: " why?\n", ...on };
  const esc = "\u001b[201~\r";
  const prompt = promptOf(
    headingOf("aside", true),
    [{ ...one, lines: ["+d", "", `+e${esc}`] }],
    (path) => path.slice(3),
  );
  assert.equal(
    prompt,
    [
      "/btw About the changes you made:",
      "",
      "a.py, lines 13 to 14",
      "> +d",
      "> ...",
      "> +e\\u001b[201~\\u000d",
      "why?",
    ].join("\n"),
  );
  assert.equal(linesNamed({ from: 3, to: 3, old: true }), "line 3, before");
  assert.equal(linesNamed({ from: null, to: null, old: false }), "");
});

test("comments go to the session of the conversation first, of those whose terminal shows", () => {
  /** @param {string} id @param {object} [more] */
  const run = (id, more = {}) =>
    /** @type {Run} */ (
      /** @type {unknown} */ ({
        id,
        project: { slug: "api-1" },
        status: "running",
        terminal: 7,
        conversation: { id: `c-${id}` },
        ...more,
      })
    );
  const runs = [
    run("1"),
    run("2"),
    run("3", { terminal: null }),
    run("4", { status: "ended" }),
    run("5", { project: { slug: "web-1" } }),
  ];
  const { own, others } = sessionsFor(runs, "api-1", "c-2");
  assert.deepEqual([own?.id, others.map((one) => one.id)], ["2", ["1"]]);
  assert.equal(sessionsFor([run("6", { conversation: null })], "api-1", "").own, null);
});

test("a text left for a terminal is there once, for that one, and not for long", (context) => {
  leaveDraft("/terminal#a", "hello");
  assert.equal(takeDraft("/terminal#b"), "");
  assert.equal(takeDraft("/terminal#a"), "hello");
  assert.equal(takeDraft("/terminal#a"), "");
  leaveDraft("/terminal#a", "hello");
  const now = Date.now();
  context.mock.method(Date, "now", () => now + 3_600_000);
  assert.equal(takeDraft("/terminal#a"), "");
  stored.set("airlock-draft", "{");
  assert.equal(takeDraft("/terminal#a"), "");
});

test("a prompt says whether it is of changes or of the code as it is", () => {
  assert.equal(headingOf("aside", false), "/btw About this code:");
  assert.match(headingOf("agent", false), /^Give this to a subagent .* about this code:$/);
  assert.equal(headingOf("other", false), "About this code:");
  assert.equal(headingOf("other", true), "About these changes to the project:");
});
