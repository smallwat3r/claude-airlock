// The map of the files a conversation changed (components/treemap.js):
// how much of what changed was added says its colour, the files as a tree
// of their directories from the one they share, the boxes laid out as
// near to squares as they go and as large as their share, those too
// small together, a box chosen and the files it holds, and the map as it
// is drawn.

import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { h, render } from "preact";
import {
  changeTone,
  boxSaid,
  choiceOf,
  commonParts,
  FilesMap,
  fileTree,
  mapLayout,
  squarify,
} from "/assets/js/components/treemap.js";
import { drawing, found, hasClass } from "./drawing.mjs";

/** @import { ReviewFile } from "/assets/js/types" */

/**
 * A file changed, by calls that added and removed so many lines
 * @param {string} path
 * @param {Partial<ReviewFile>} [more]
 * @returns {ReviewFile}
 */
const fileOf = (path, more = {}) => ({
  place: 0,
  path,
  outside: false,
  became: "modified",
  changes: 1,
  turns: [1],
  added: 10,
  removed: 0,
  failed: 0,
  last: 1_765_000_100,
  ...more,
});

/** @param {{ x: number, y: number, w: number, h: number }} one @param {{ x: number, y: number, w: number, h: number }} other */
const overlap = (one, other) =>
  Math.max(0, Math.min(one.x + one.w, other.x + other.w) - Math.max(one.x, other.x)) *
  Math.max(0, Math.min(one.y + one.h, other.y + other.h) - Math.max(one.y, other.y));

test("a box is coloured by how much of what changed in it was added", () => {
  assert.equal(changeTone({ added: 10, removed: 0 }), "added");
  assert.equal(changeTone({ added: 7, removed: 3 }), "mostly-added");
  assert.equal(changeTone({ added: 5, removed: 5 }), "even");
  assert.equal(changeTone({ added: 3, removed: 7 }), "mostly-removed");
  assert.equal(changeTone({ added: 0, removed: 4 }), "removed");
  assert.equal(changeTone({ added: 0, removed: 0 }), "none");
});

test("the directory files share is as many parts of their paths as all their directories have", () => {
  const split = (/** @type {string[]} */ paths) => paths.map((path) => path.split("/"));
  assert.equal(commonParts(split(["/home/me/api/a.py", "/home/me/api/src/b.py"])), 4);
  assert.equal(commonParts(split(["/home/me/api/src/b.py"])), 5);
  assert.equal(commonParts(split(["/home/me/a.py", "/tmp/b.py"])), 1);
  assert.equal(commonParts(split(["a.py", "src/b.py"])), 0);
  assert.equal(commonParts([]), 0);
});

test("boxes fill their rectangle, each as large as its share, none over another", () => {
  const values = [6, 6, 4, 3, 2, 2, 1];
  const rect = { x: 10, y: 20, w: 600, h: 400 };
  const boxes = squarify(values, rect);
  const total = values.reduce((all, value) => all + value, 0);
  boxes.forEach((box, at) => {
    const share = ((values[at] ?? 0) / total) * rect.w * rect.h;
    assert.ok(Math.abs(box.w * box.h - share) < 1e-6, `box ${at} is as large as its share`);
    assert.ok(box.x >= rect.x - 1e-9 && box.x + box.w <= rect.x + rect.w + 1e-6);
    assert.ok(box.y >= rect.y - 1e-9 && box.y + box.h <= rect.y + rect.h + 1e-6);
    // Squarified: no box much longer than it is wide here
    assert.ok(Math.max(box.w / box.h, box.h / box.w) < 4, `box ${at} is near to a square`);
    boxes.slice(at + 1).forEach((other) => assert.ok(overlap(box, other) < 1e-6));
  });
  // In the order given, whatever order they were laid out in
  const unsorted = squarify([1, 6], rect);
  assert.ok(
    (unsorted[1]?.w ?? 0) * (unsorted[1]?.h ?? 0) > (unsorted[0]?.w ?? 0) * (unsorted[0]?.h ?? 0),
  );
  assert.deepEqual(
    squarify([0, 0], rect).map((box) => box.w * box.h),
    [0, 0],
  );
});

test("files are a tree of their directories from the one they share, a run of one as one", () => {
  const tree = fileTree([
    fileOf("/home/me/api/app/gateway/limit.py", { added: 70, removed: 10, failed: 1 }),
    fileOf("/home/me/api/app/gateway/clients.py", { added: 5, removed: 5 }),
    fileOf("/home/me/api/docs/guides/limits.md", { added: 20 }),
  ]);
  assert.ok(tree);
  assert.equal(tree.name, "/home/me/api");
  assert.deepEqual(
    tree.children.map((child) => child.name),
    ["app/gateway", "docs/guides"],
  );
  const [app, docs] = tree.children;
  assert.equal(app?.path, "/home/me/api/app/gateway");
  assert.deepEqual(
    app?.children.map((child) => child.name),
    ["limit.py", "clients.py"],
  );
  assert.equal(docs?.children[0]?.file?.path, "/home/me/api/docs/guides/limits.md");
  assert.deepEqual(tree.tally, {
    files: 3,
    calls: 3,
    added: 95,
    removed: 15,
    failed: 1,
    last: 1_765_000_100,
  });
});

test("a file of no line changed still has a share, and those outside the project one apart", () => {
  const tree = fileTree([
    fileOf("/home/me/api/a.py", { added: 1000 }),
    fileOf("/home/me/api/b.py", { added: 0 }),
    fileOf("/home/me/.config/gh/hosts.yml", { added: 1, outside: true }),
  ]);
  assert.ok(tree);
  assert.equal(tree.name, "");
  const [own, outside] = tree.children;
  assert.equal(own?.name, "/home/me/api");
  const empty = own?.children.find((child) => child.name === "b.py");
  assert.ok((empty?.weight ?? 0) > 50, "a floor of the lines of all over the files");
  assert.equal(outside?.outside, true);
  assert.equal(outside?.name, "/home/me/.config/gh");
  assert.ok((outside?.weight ?? 0) >= ((own?.weight ?? 0) * 0.1) / 0.9 - 1e-9);
  assert.equal(outside?.tally.added, 1, "its lines as they are");
  assert.equal(fileTree([]), null);
});

test("the map lays a directory before what it holds, within its bounds, the small ones together", () => {
  const files = [
    fileOf("/p/src/big.py", { added: 5000 }),
    ...Array.from({ length: 300 }, (_, at) => fileOf(`/p/src/small${at}.py`, { added: 1 })),
    fileOf("/p/tests/test_big.py", { added: 3000 }),
    ...Array.from({ length: 12 }, (_, at) => fileOf(`/p/vendor/lib/part${at}.c`, { added: 1 })),
  ];
  const boxes = mapLayout(fileTree(files), 600, 200);
  for (const box of boxes) {
    assert.ok(box.x >= 0 && box.y >= 0 && box.x + box.w <= 600 && box.y + box.h <= 200, box.key);
  }
  assert.equal(boxes[0]?.kind, "dir");
  assert.equal(boxes[0]?.path, "/p");
  const big = boxes.find((box) => box.path === "/p/src/big.py");
  assert.equal(big?.kind, "file");
  const more = boxes.find((box) => box.kind === "more");
  assert.ok(more, "the small files of src as one box");
  assert.equal(more?.path, "/p/src");
  assert.equal(more?.paths.length, more?.tally.files);
  assert.ok((more?.tally.files ?? 0) >= 2);
  const src = boxes.findIndex((box) => box.path === "/p/src");
  assert.ok(src >= 0 && src < boxes.indexOf(/** @type {typeof boxes[number]} */ (big)));
  // Every file once, as a box of its own or among those of one
  const held = boxes
    .filter((box) => box.kind !== "dir")
    .flatMap((box) => box.paths)
    .sort();
  assert.deepEqual(held, files.map((file) => file.path).sort());
  assert.deepEqual(mapLayout(null, 600, 200), []);
});

test("a directory with no room for what it holds is one box that counts its files", () => {
  const files = [
    ...Array.from({ length: 28 }, (_, at) => fileOf(`/p/f${at}.py`, { added: 1000 })),
    fileOf("/p/tiny/one.py", { added: 1 }),
    fileOf("/p/tiny/two.py", { added: 1 }),
  ];
  const boxes = mapLayout(fileTree(files), 600, 200);
  const tiny = boxes.find((box) => box.path === "/p/tiny");
  assert.equal(tiny?.kind, "fold");
  assert.equal(tiny?.tally.files, 2);
  assert.ok(!boxes.some((box) => box.path === "/p/tiny/one.py"));
  assert.deepEqual([...(tiny?.paths ?? [])].sort(), ["/p/tiny/one.py", "/p/tiny/two.py"]);
});

test("a box chosen holds its files, a directory those changed under it since too", () => {
  const files = [
    fileOf("/p/src/a.py", { added: 500 }),
    fileOf("/p/src/b.py", { added: 400 }),
    fileOf("/p/docs/c.md", { added: 300 }),
  ];
  const boxes = mapLayout(fileTree(files), 600, 300);
  const src = boxes.find((box) => box.path === "/p/src");
  const docs = boxes.find((box) => box.path === "/p/docs/c.md");
  assert.ok(src && docs);
  const dir = choiceOf(src);
  assert.equal(boxSaid(src), "/p/src/");
  assert.ok(dir.has(fileOf("/p/src/a.py")));
  assert.ok(dir.has(fileOf("/p/src/later.py")), "a file changed since under it");
  assert.ok(!dir.has(fileOf("/p/srcs/x.py")));
  assert.ok(!dir.has(fileOf("/p/src/x.py", { outside: true })));
  const file = choiceOf(docs);
  assert.equal(boxSaid(docs), "/p/docs/c.md");
  assert.ok(file.has(fileOf("/p/docs/c.md")));
  assert.ok(!file.has(fileOf("/p/docs/d.md")));
});

/** @type {ReturnType<typeof drawing>} */
let page;
beforeEach(() => {
  page = drawing();
});
afterEach(() => {
  render(null, page.root);
  page.end();
});

test("the map draws a box for each file, marked outside, failed and by its colour", () => {
  const files = [
    fileOf("/home/me/api/app/limit.py", { added: 80, removed: 2, failed: 2 }),
    fileOf("/home/me/api/app/old.py", { added: 0, removed: 40 }),
    fileOf("/home/me/.config/gh/hosts.yml", { added: 3, outside: true }),
  ];
  render(
    h(FilesMap, { files, chosen: "f:/home/me/api/app/old.py", onChoose: () => {} }),
    page.root,
  );
  const boxes = found(page.root, (element) => hasClass(element, "treemap__box"));
  /** @param {string} key */
  const box = (key) => boxes.find((one) => one.getAttribute("data-box") === key);
  const limit = box("f:/home/me/api/app/limit.py");
  assert.ok(limit && hasClass(limit, "treemap__box--failed"));
  assert.ok(hasClass(limit, "treemap__box--added"));
  const old = box("f:/home/me/api/app/old.py");
  assert.ok(old && hasClass(old, "treemap__box--removed"));
  assert.ok(hasClass(old, "treemap__box--chosen"));
  const away = box("fo:/home/me/.config/gh/hosts.yml");
  assert.ok(away && hasClass(away, "treemap__box--outside"));
  assert.ok(!hasClass(away, "treemap__box--failed"));
  const [figure] = found(page.root, (element) => hasClass(element, "treemap"));
  assert.equal(figure?.getAttribute("aria-label"), "files changed, +83 -42 in 3 files");
});
