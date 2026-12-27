// The code of a project as the page shows it (views/code.js): the rows of
// its tree as directories open, the files found by a name, and the lines
// of a file in the colours of its language (components/source.js).

import assert from "node:assert/strict";
import { test } from "node:test";
import { BLOCK, blocksOf, linesOf, unchanged } from "/assets/js/components/source.js";
import { treeRows } from "/assets/js/components/tree.js";
import { dirsOver, filesFound, openRows, pathsOf } from "/assets/js/views/code.js";

const DIRS = [
  { path: "", files: ["README.md"] },
  { path: "src/app", files: ["main.py", "main_test.py"] },
  { path: "src/app/io", files: ["x.py"] },
  { path: "test", files: ["t.py"] },
];
const PATHS = pathsOf(DIRS);
const ROWS = treeRows(PATHS, (path) => path);

/** @param {string[]} open */
const shown = (...open) =>
  openRows(ROWS, new Set(open)).map(({ depth, name }) => `${depth} ${name}`);

test("the files are at their paths below the project", () => {
  assert.deepEqual(PATHS, [
    "README.md",
    "src/app/main.py",
    "src/app/main_test.py",
    "src/app/io/x.py",
    "test/t.py",
  ]);
});

test("a tree shows what is in the directories open alone", () => {
  assert.deepEqual(shown(), ["0 src/app", "0 test", "0 README.md"]);
  assert.deepEqual(shown("src/app"), [
    "0 src/app",
    "1 io",
    "1 main_test.py",
    "1 main.py",
    "0 test",
    "0 README.md",
  ]);
  // One open in one that is closed shows once that is open too
  assert.deepEqual(shown("src/app/io"), shown());
  assert.deepEqual(shown("src/app", "src/app/io").slice(0, 3), ["0 src/app", "1 io", "2 x.py"]);
});

test("the directories over a file are those that open to show it", () => {
  assert.deepEqual(dirsOver(ROWS, "src/app/io/x.py"), ["src/app", "src/app/io"]);
  assert.deepEqual(dirsOver(ROWS, "README.md"), []);
  assert.deepEqual(dirsOver(ROWS, "src/application.py"), []);
});

test("a file is found by words of its path, the nearest by its name first", () => {
  const paths = ["src/main/other.py", "src/domain.py", "src/app/main.py", "main.py", "b/main"];
  assert.deepEqual(filesFound(paths, "main"), [
    "b/main",
    "main.py",
    "src/app/main.py",
    "src/domain.py",
    "src/main/other.py",
  ]);
  assert.deepEqual(filesFound(paths, "APP main"), ["src/app/main.py"]);
  assert.deepEqual(filesFound(paths, "nothing"), []);
});

test("the end of the last line begins none", () => {
  assert.deepEqual(linesOf("a\r\nb\n"), ["a", "b"]);
  assert.deepEqual(linesOf("a\n\n"), ["a", ""]);
  assert.deepEqual(linesOf(""), []);
  assert.deepEqual(unchanged("a\n")[0]?.hunks, [{ old: 1, new: 1, lines: [" a"], by: [] }]);
});

test("a string opened in a block of lines goes on in the next, whichever is asked for", () => {
  const lines = Array.from({ length: BLOCK + 2 }, () => "text");
  lines[BLOCK - 1] = 'x = """opened';
  lines[BLOCK + 1] = 'closed""" + 1';
  const blocks = blocksOf(lines, "a.py");
  assert.equal(blocks.many, 2);
  const [first, second] = blocks.of(1);
  assert.deepEqual(first, [{ text: "text", kind: "string" }]);
  assert.equal(second?.[0]?.text, 'closed"""');
  assert.equal(blocks.of(0).length, BLOCK);
});
