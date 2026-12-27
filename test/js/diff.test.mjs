// How a diff is drawn (components/diff.js) and its code coloured
// (components/code.js): the numbers of its lines, which line became
// which, the words that changed, and what each piece of a line is.

import assert from "node:assert/strict";
import { test } from "node:test";
import {
  changedWords,
  familyOf,
  markedPieces,
  openBefore,
  piecesOf,
} from "/assets/js/components/code.js";
import { drawnHunk, pairedLines } from "/assets/js/components/diff.js";
import { hunkSaid } from "/assets/js/hunks.js";

/** @import { DiffRow } from "/assets/js/components/diff.js" */

/**
 * The pieces of a line that have a colour, as kind:text
 * @param {string} text
 * @param {string} path
 */
const coloured = (text, path) =>
  piecesOf(text, familyOf(path)).pieces.flatMap((piece) =>
    piece.kind ? [`${piece.kind}:${piece.text}`] : [],
  );
/** @param {DiffRow | null} row */
const textOf = (row) => row && row.pieces.map((piece) => piece.text).join("");

test("the pieces of a line are of the language its file's name says", () => {
  assert.deepEqual(coloured('    return "a # b", 12  # why', "p/a.py"), [
    "keyword:return",
    'string:"a # b"',
    "number:12",
    "comment:# why",
  ]);
  assert.deepEqual(coloured("const at = find(it); // it's", "a.ts"), [
    "keyword:const",
    "name:find",
    "comment:// it's",
  ]);
  assert.deepEqual(coloured("name: on  # x", "ci.yml"), ["name:name", "keyword:on", "comment:# x"]);
  assert.deepEqual(coloured("echo ${a#b} 'c'", "run.sh"), ["string:'c'"]);
  assert.deepEqual(coloured("SELECT count(*) FROM t", "q.sql"), [
    "keyword:SELECT",
    "name:count",
    "keyword:FROM",
  ]);
  assert.deepEqual(coloured("fn a<'b>(c: &'b str)", "a.rs"), ["keyword:fn"]);
  assert.equal(familyOf("LICENSE"), null);
  assert.ok(familyOf("Dockerfile.dev"));
});

test("the pieces of a line are the line, whatever it holds", () => {
  const lines = [
    '"',
    "/*",
    "'''",
    "a\\",
    '"\\',
    "\t\tx",
    "",
    '<a href="x">é</a>',
    "0x",
    "$",
    "`${",
  ];
  for (const line of lines) {
    for (const path of ["a.py", "a.js", "a.html", "a.md", "a.css", "a.el", "a.toml", "a"]) {
      const { pieces } = piecesOf(line, familyOf(path));
      assert.equal(pieces.map((piece) => piece.text).join(""), line, `${line} of ${path}`);
    }
  }
});

test("a comment or a string goes on over lines until its end", () => {
  const family = familyOf("a.js");
  const first = piecesOf("a /* b", family);
  assert.deepEqual(first.left, { end: "*/", kind: "comment" });
  const next = piecesOf("c */ return", family, first.left);
  assert.equal(next.left, null);
  assert.deepEqual(next.pieces[0], { text: "c */", kind: "comment" });
});

test("lines that start within a comment or a string are told by its end", () => {
  const python = familyOf("a.py");
  assert.deepEqual(openBefore(["  the end.", '  """', "x = 1"], python), {
    end: '"""',
    kind: "string",
  });
  assert.equal(openBefore(['  """What it does."""', "x = 1"], python), null);
  assert.equal(openBefore(['x = """', "text"], python), null);
  assert.deepEqual(openBefore([" * b", " */", "/* c */"], familyOf("a.c")), {
    end: "*/",
    kind: "comment",
  });
  assert.equal(openBefore(["/* c */"], familyOf("a.c")), null);
});

test("the words that changed are marked, of lines alike enough alone", () => {
  assert.deepEqual(changedWords("a = find(b, c)", "a = found(b, c)"), {
    old: [[4, 8]],
    now: [[4, 9]],
  });
  // Two words changed with a blank between them are one span
  assert.deepEqual(changedWords("keep this one two end", "keep this six ten end")?.old, [[10, 17]]);
  assert.equal(changedWords("return True", "print(values)"), null);
  assert.equal(changedWords("", "x"), null);
});

test("pieces are cut where what is marked starts and ends", () => {
  const pieces = [
    { text: "ab", kind: null },
    { text: "cdef", kind: /** @type {const} */ ("string") },
  ];
  assert.deepEqual(markedPieces(pieces, [[1, 4]]), [
    { text: "a", kind: null, marked: false },
    { text: "b", kind: null, marked: true },
    { text: "cd", kind: "string", marked: true },
    { text: "ef", kind: "string", marked: false },
  ]);
});

test("a line removed is paired with the line it became, in order", () => {
  const pairs = pairedLines(["a = one(1)", "gone"], ["import x", "a = one(2)"]);
  assert.deepEqual(
    pairs.map(({ at, to }) => [at, to]),
    [[0, 1]],
  );
});

test("a hunk is numbered on both sides and drawn beside itself", () => {
  const lines = [" top", "-a = one(1)", "+import x", "+a = one(2)", " end"];
  const { rows, sides } = drawnHunk({ old: 7, new: 9, lines }, "a.py");
  assert.deepEqual(
    rows.map((row) => [row.kind, row.old, row.now]),
    [
      ["same", 7, 9],
      ["removed", 8, null],
      ["added", null, 10],
      ["added", null, 11],
      ["same", 9, 12],
    ],
  );
  assert.deepEqual(
    sides.map(([was, is]) => [textOf(was), textOf(is)]),
    [
      ["top", "top"],
      [null, "import x"],
      ["a = one(1)", "a = one(2)"],
      ["end", "end"],
    ],
  );
});

test("every line of a hunk is on its side once, however they are paired", () => {
  const lines = ["-a b c 1", "-x", "-a b c 2", "+a b c 3", " s", "+n", "-late", "+a", "+b"];
  const { sides } = drawnHunk({ old: null, new: null, lines }, "a");
  const side = (/** @type {0 | 1} */ at) => sides.flatMap((pair) => textOf(pair[at]) ?? []);
  assert.deepEqual(side(0), ["a b c 1", "x", "a b c 2", "s", "late"]);
  assert.deepEqual(side(1), ["a b c 3", "s", "n", "a", "b"]);
});

test("where a hunk is, is said as a diff says it", () => {
  assert.equal(hunkSaid({ old: 7, new: 9, lines: [" a", "-b", "+c", "+d"] }), "@@ -7,2 +9,3 @@");
  assert.equal(hunkSaid({ old: 1, new: 1, lines: ["+a"] }), "@@ -0,0 +1,1 @@");
  assert.equal(hunkSaid({ old: null, new: null, lines: ["+a"] }), "@@ line not known @@");
});
