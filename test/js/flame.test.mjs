// The programs of a conversation as a tree over time (components/
// flame.js): each under the one that started it, those side by side
// stacked, what is too narrow drawn as one, what a pointer points and
// what the tree leaves out. And the words of the filter a click writes
// (views/conversation/commands.js).

import assert from "node:assert/strict";
import { test } from "node:test";
import {
  childrenOf,
  containerTag,
  drawnOf,
  drawnTo,
  MOST_ROWS,
  pointedAt,
  pointedSaid,
  ranSaid,
  topOf,
  treeCutSaid,
  treeLayout,
  treeSpans,
  treeTicks,
  underOf,
} from "/assets/js/components/flame.js";
import { foldedAxis, LABEL } from "/assets/js/components/timeline.js";
import { commandsAsked, treePicked, treeWord } from "/assets/js/views/conversation/commands.js";

/**
 * A program of the tree
 * @param {number} i
 * @param {number | null} up
 * @param {number} t
 * @param {number | null} ran
 * @param {object} [more]
 */
const program = (i, up, t, ran, more = {}) => ({
  i,
  up,
  t,
  ran,
  name: `p${i}`,
  line: `p${i} --flag`,
  exit: "",
  failed: false,
  call: "",
  opened: [],
  opens: 0,
  container: "",
  ...more,
});

/**
 * The answer of a tree of programs
 * @param {object[]} programs
 * @param {object} [more]
 */
const answerOf = (programs, more = {}) => ({
  schema: 1,
  made: 0,
  programs,
  calls: {},
  all: programs.length,
  kept: programs.length,
  end: 100,
  ...more,
});

/** Where each program is drawn, by its place: its row */
const rows = (/** @type {ReturnType<typeof treeLayout>} */ layout) =>
  Object.fromEntries(layout.placed.map((one) => [one.p, one.row]));

test("a program whose end is not known is drawn to the end, never before it started", () => {
  assert.equal(drawnTo(program(0, null, 10, 5), 100), 15);
  assert.equal(drawnTo(program(0, null, 10, null), 100), 100);
  assert.equal(drawnTo(program(0, null, 10, null), 4), 10);
  assert.equal(drawnTo(program(0, null, 10, -3), 100), 10);
});

test("each program is under the one that started it, one said to come after it is none's", () => {
  const { children, roots } = childrenOf([
    program(0, null, 0, 10),
    program(1, 0, 1, 2),
    program(2, 0, 3, 2),
    program(3, 9, 4, 1),
    program(4, 4, 5, 1),
  ]);
  assert.deepEqual(children, [[1, 2], [], [], [], []]);
  assert.deepEqual(roots, [0, 3, 4]);
});

test("programs one after another share a row, those side by side are stacked with what they started", () => {
  const programs = [
    program(0, null, 0, 100),
    // One after another under the first
    program(1, 0, 1, 2),
    program(2, 0, 4, 2),
    // Side by side, the first with a program under it
    program(3, 0, 10, 10),
    program(4, 3, 11, 5),
    program(5, 0, 12, 4),
  ];
  const layout = treeLayout(programs, 100);
  assert.deepEqual(rows(layout), { 0: 0, 1: 1, 2: 1, 3: 1, 4: 2, 5: 3 });
  assert.equal(layout.rows, 4);
  assert.equal(layout.left, 0);
  // In the order of time
  assert.deepEqual(
    layout.placed.map((one) => one.p),
    [0, 1, 2, 3, 4, 5],
  );
});

test("a program that runs on overlaps all started after it, whatever end it is drawn to", () => {
  const programs = [program(0, null, 0, null), program(1, 0, 1, null), program(2, 0, 5, 1)];
  assert.deepEqual(rows(treeLayout(programs, 6)), { 0: 0, 1: 1, 2: 2 });
  assert.deepEqual(rows(treeLayout(programs, 1000)), { 0: 0, 1: 1, 2: 2 });
});

test("programs further down than the most rows are counted, not drawn", () => {
  // A line of programs, each started by the one before
  const programs = Array.from({ length: MOST_ROWS + 3 }, (_, place) =>
    program(place, place ? place - 1 : null, place, 100),
  );
  // The first, which started the one that started all others, is left out
  const layout = treeLayout(programs, 200);
  assert.equal(layout.rows, MOST_ROWS);
  assert.equal(layout.left, 2);
  assert.equal(layout.placed.length, MOST_ROWS);
  assert.equal(layout.placed[0]?.p, 1);
  assert.equal(treeLayout(programs, 200, 5).left, MOST_ROWS - 3);
});

test("a block takes the rows of one that ended, and those it does not need stay free", () => {
  const programs = [
    // Three rows taken until 1
    program(0, null, 0, 1),
    program(1, 0, 0.1, 0.9),
    program(2, 0, 0.2, 0.8),
    // The first of them, then the second, the third taken until 3.5 by
    // one that started two
    program(3, null, 2, 1),
    program(4, null, 2.5, 1),
    program(5, null, 2.6, 1),
    program(6, 5, 2.7, 0.5),
  ];
  assert.deepEqual(rows(treeLayout(programs, 100)), { 0: 0, 1: 1, 2: 2, 3: 0, 4: 1, 5: 2, 6: 3 });
});

/**
 * The milliseconds a layout of programs takes
 * @param {object[]} programs
 */
const took = (programs) => {
  const began = performance.now();
  treeLayout(programs, 100);
  return performance.now() - began;
};

/**
 * Whether laying out some programs takes less than so many times what
 * laying out others takes, in one of three tries of the others then
 * them: what else the machine runs slows both of a try alike as it comes
 * and goes, and can still slow one of them
 * @param {object[]} programs
 * @param {object[]} others
 * @param {number} times
 */
const quick = (programs, others, times) => {
  for (let tries = 0; tries < 3; tries += 1) {
    const bound = times * took(others);
    if (took(programs) < bound) return true;
  }
  return false;
};

test("a line of programs each starting the next is laid out as a short one, in about the time as many one after another take", () => {
  // As many as the server lets through: a script that starts a copy of
  // itself and ends, again and again
  const many = 4000;
  const line = Array.from({ length: many }, (_, place) =>
    program(place, place ? place - 1 : null, place * 0.01, 0.005),
  );
  const layout = treeLayout(line, 100);
  const short = treeLayout(line.slice(0, MOST_ROWS + 2), 100);
  assert.deepEqual(layout.placed, short.placed);
  assert.equal(layout.rows, MOST_ROWS);
  assert.equal(layout.left, many - 1 - MOST_ROWS);
  // One program that started all the others, one after another: each
  // takes the row the one before it let go of, as many programs laid out
  // in a time that grows as their number does. Ten times that leaves
  // room for what else the machine runs, where a layout that copies what
  // a block holds into each block over it takes a hundred times as long
  // or more.
  const after = Array.from({ length: many }, (_, place) =>
    program(place, place ? 0 : null, place * 0.01, place ? 0.005 : null),
  );
  assert.ok(quick(line, after, 10));
});

test("the one program that started the one that started all others is left out, once", () => {
  const { children, roots } = childrenOf([
    program(0, null, 0, null, { name: "docker-init" }),
    program(1, 0, 1, null, { name: "claude" }),
    program(2, 1, 2, 1),
    program(3, 1, 4, 1),
  ]);
  assert.deepEqual(topOf(roots, children), [1]);
  // A line of programs each starting one is drawn from its second
  assert.deepEqual(topOf([0], [[1], [2], []]), [1]);
  // Two at the top, or one that started two, are drawn as they are
  assert.deepEqual(topOf([0, 3], [[1], [2], [], []]), [0, 3]);
  assert.deepEqual(topOf([0], [[1, 2], [], []]), [0]);
  assert.deepEqual(topOf([], []), []);
});

test("the axis folds the pauses between programs, not the time a program that started others ran", () => {
  const programs = [
    program(0, null, 0, null),
    program(1, 0, 10, 2),
    program(2, 0, 500, 3),
    program(3, 2, 501, 1),
  ];
  assert.deepEqual(treeSpans(programs, 600), [
    [0, 0],
    [10, 12],
    [500, 500],
    [501, 502],
  ]);
  // A program that started none and runs on is its time whole
  assert.deepEqual(treeSpans([program(0, null, 0, null)], 50), [[0, 50]]);
});

test("the axis names round times, and where it has room for fewer than two the start of each run", () => {
  const folding = { after: 10, width: 6, share: 0.2, least: 2 };
  const said = (/** @type {number} */ t) => `Dec 16, ${t}`;
  const wide = foldedAxis([[0, 3600]], null, 0, 1000, folding);
  const round = treeTicks(wide, said, 1000);
  assert.ok(round.length >= 2);
  assert.ok(round.every((one) => !one.start && one.t % 60 === 0));
  // Programs far apart on a narrow drawing: too little of each run for a
  // round time in it
  const runs = [
    [1001, 1004],
    [5001, 5004],
    [9001, 9004],
  ];
  const narrow = foldedAxis(/** @type {[number, number][]} */ (runs), null, 0, 260, folding);
  const ticks = treeTicks(narrow, said, 260);
  const starts = ticks.filter((one) => one.start);
  // The second starts too near the first to be named
  assert.deepEqual(
    starts.map((one) => one.t),
    [1001, 9001],
  );
  // Each from where its run starts, none over another or past the end
  const spans = ticks.map(({ t, said, start }) => {
    const width = said.length * LABEL.letter;
    const x = narrow.x(t);
    return start ? [x, x + width] : [x - width / 2, x + width / 2];
  });
  for (const [place, [from, to]] of spans.entries()) {
    assert.ok(from >= 0 && to <= 260);
    const next = spans[place + 1];
    if (next) assert.ok(to + LABEL.gap <= next[0]);
  }
});

/** An axis of a pixel a second from a time */
const axisFrom = (/** @type {number} */ from, /** @type {number} */ to) => ({
  x: (/** @type {number} */ t) => t - from,
  from,
  to,
});

test("programs too narrow to tell apart are drawn as one, which holds them and says how many failed", () => {
  const programs = [
    program(0, null, 0, 100),
    program(1, 0, 10, 0.5),
    program(2, 0, 11, 0.5, { failed: true }),
    program(3, 0, 12, 0.5),
    // A gap, then one wide enough to be drawn alone
    program(4, 0, 30, 20),
    program(5, 0, 60, 0.5),
  ];
  const layout = treeLayout(programs, 100);
  const drawn = drawnOf(layout.placed, programs, axisFrom(0, 100));
  const said = drawn.map((one) =>
    one.kind === "many" ? ["many", one.row, one.ps, one.failed] : ["program", one.row, one.p],
  );
  assert.deepEqual(said, [
    ["program", 0, 0],
    ["many", 1, [1, 2, 3], 1],
    ["program", 1, 4],
    ["many", 1, [5], 0],
  ]);
  const [, many] = drawn;
  assert.ok(many && many.kind === "many");
  assert.deepEqual([many.from, many.to, many.x0, many.x1], [10, 12.5, 10, 12.5]);
  // Out of the zoom, nothing
  assert.deepEqual(
    drawnOf(layout.placed, programs, axisFrom(200, 300)).map((one) => one.key),
    [],
  );
});

test("a pointer points what is drawn on its row, or near it", () => {
  const programs = [program(0, null, 0, 100), program(1, 0, 10, 20), program(2, 0, 40, 20)];
  const drawn = drawnOf(treeLayout(programs, 100).placed, programs, axisFrom(0, 100));
  assert.equal(pointedAt(drawn, 1, 15)?.key, "p-1");
  assert.equal(pointedAt(drawn, 1, 32)?.key, "p-1");
  assert.equal(pointedAt(drawn, 1, 38)?.key, "p-2");
  assert.equal(pointedAt(drawn, 1, 35), null);
  assert.equal(pointedAt(drawn, 0, 35)?.key, "p-0");
  assert.equal(pointedAt(drawn, 2, 15), null);
});

test("a program's tree is it and every program under it", () => {
  const programs = [
    program(0, null, 0, 10),
    program(1, 0, 1, 2),
    program(2, 1, 1, 1),
    program(3, 0, 5, 1),
    program(4, null, 6, 1),
  ];
  assert.deepEqual([...underOf(programs, 1)].sort(), [1, 2]);
  assert.deepEqual([...underOf(programs, 0)].sort(), [0, 1, 2, 3]);
  assert.deepEqual([...underOf(programs, 4)], [4]);
});

test("the tree says what it leaves out", () => {
  const programs = [program(0, null, 0, 1)];
  assert.equal(treeCutSaid(answerOf(programs), 0), "");
  assert.equal(
    treeCutSaid(answerOf(programs, { all: 5000 }), 2),
    `the first 1 of 5,000 programs are drawn, 2 programs further down than ${MOST_ROWS} rows are not`,
  );
});

test("what a program's tooltip says: its line, how long it ran, how it ended and its call", () => {
  const programs = [
    program(0, null, 0, null, { name: "bash" }),
    program(1, 0, 10, 5.5, {
      name: "make",
      line: "make test",
      exit: "exit 2",
      failed: true,
      call: "7",
      opened: [
        [11, false],
        [12, true],
      ],
      opens: 3,
    }),
  ];
  const answer = answerOf(programs, {
    calls: {
      7: {
        i: 9,
        tool: "bash",
        why: "Run the tests",
        done: true,
        failed: true,
        exit: 2,
        meaning: "",
        interrupted: false,
      },
    },
  });
  const drawn = drawnOf(treeLayout(programs, 100).placed, programs, axisFrom(0, 100));
  const made = drawn.find((one) => one.key === "p-1");
  assert.ok(made);
  const said = pointedSaid(made, answer, 0, 100, false);
  assert.equal(said.title, "make");
  assert.equal(said.wrong, true);
  const rowsSaid = Object.fromEntries(said.rows.filter(([name]) => name));
  assert.equal(rowsSaid.ran, "5.5s");
  assert.equal(rowsSaid.ended, "exit 2");
  assert.equal(rowsSaid.from, "bash");
  assert.equal(rowsSaid.call, "bash, exit 2");
  assert.equal(rowsSaid.opened, "3 connections, 1 went wrong");
  assert.deepEqual(
    said.rows.filter(([name]) => !name).map(([, line]) => line),
    ["make test", "Run the tests"],
  );
  // Failed with its call, how it ended not told
  const told = answerOf([program(0, null, 0, 5, { failed: true })]);
  const one = drawnOf(treeLayout(told.programs, 100).placed, told.programs, axisFrom(0, 100))[0];
  assert.ok(one);
  const endedSaid = pointedSaid(one, told, 0, 100, false).rows.find(([name]) => name === "ended");
  assert.deepEqual(endedSaid, ["ended", "code not told"]);
  assert.equal(ranSaid(programs[0], true), "runs still");
  assert.equal(ranSaid(programs[0], false), "its end was not recorded");
});

test("a program of another session is named with its container, one of the conversation's own is not", () => {
  const programs = [
    program(0, null, 0, null, { name: "make" }),
    program(1, null, 10, 5, { name: "make", container: "claude-proj-2" }),
    // Of no name, of either
    program(2, null, 20, 5, { name: "" }),
    program(3, null, 30, 5, { name: "", container: "claude-proj-2" }),
  ];
  const answer = answerOf(programs);
  const drawn = drawnOf(treeLayout(programs, 100).placed, programs, axisFrom(0, 100));
  const titles = drawn.map((one) => pointedSaid(one, answer, 0, 100, false).title);
  assert.deepEqual(titles, ["make", "[claude-proj-2] make", "?", "[claude-proj-2] ?"]);
  assert.equal(containerTag(programs[1]), "[claude-proj-2] ");
  assert.equal(containerTag(programs[0]), "");
});

test("a click on a program writes the word of its tree, which the list asks for", () => {
  assert.equal(treeWord(42), "tree:42");
  assert.deepEqual(commandsAsked("tree:42 is:failed make").tree, ["42"]);
  assert.deepEqual(commandsAsked("-tree:7").not_tree, ["7"]);
  assert.equal(treePicked("is:failed tree:42"), 42);
  for (const text of ["", "tree:x", "tree:1,2", "tree:1 tree:2", "-tree:3", "tree:-1"]) {
    assert.equal(treePicked(text), null, text);
  }
});
