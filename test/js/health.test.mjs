// The health of a session over time. Its board (HealthBoard of
// components/health.js): a row of each measure the samples have, each
// scaled to what it reached and to its limit where that is near,
// coloured by how near the limit it came, its line cut where no sample
// came and thinned to its pixels, the programs that ran in the span of a
// sample, and of one that runs, followed, the time running on to now by
// the dashboard's clock past the latest sample, as the timeline does,
// otherwise ending at the latest sample. A conversation's (useHealth of
// views/conversation/live.js): as its trace has it, then the newer
// samples the stream says while it is followed, which alone draw the page
// again, and what the stream said held still once it is not. Drawn in
// node's stand-in for a page (drawing.mjs).

import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { h, render } from "preact";
import { now } from "/assets/js/clock.js";
import {
  alikeOf,
  HealthBoard,
  levelOf,
  levelStops,
  memoryUnit,
  rowsOf,
  runningIn,
  scaleOf,
  segmentsOf,
  spansOf,
  thinned,
  treeOf,
  within,
} from "/assets/js/components/health.js";
import * as store from "/assets/js/store.js";
import { useHealth } from "/assets/js/views/conversation/live.js";
import { drawing, found, hasClass, until } from "./drawing.mjs";

/** @type {ReturnType<typeof drawing>} */
let page;
const clock = now.value;
beforeEach(() => {
  page = drawing();
});
afterEach(() => {
  render(null, page.root);
  page.end();
  now.value = clock;
  store.runs.value = null;
});

const GIB = 2 ** 30;

// A while for what a change of a signal draws again to be drawn
const settled = () => new Promise((resolve) => setTimeout(resolve, 20));

/**
 * A sample of health at a time, with what is given
 * @param {number} t
 * @param {object} [more]
 */
const sample = (t, more = {}) => ({
  t,
  memory: null,
  memory_limit: null,
  pids: null,
  pids_limit: null,
  cpu: null,
  cpus: null,
  stalled: null,
  flagged: "",
  ...more,
});

/**
 * A board of samples from 0 to 60, the last the most, drawn with the
 * clock at 120, and where across its rows its peak is, as a share of the
 * width they are drawn over
 * @param {boolean} runsOn
 */
function boardOf(runsOn) {
  now.value = 120;
  const points = [sample(0, { memory: 1 }), sample(30, { memory: 2 }), sample(60, { memory: 3 })];
  render(h(HealthBoard, { points, runsOn }), page.root);
  return () => {
    const [axis] = found(page.root, (element) => hasClass(element, "chart__axis"));
    const [peak] = found(
      page.root,
      (element) =>
        element.localName === "circle" &&
        hasClass(/** @type {never} */ (element.parentNode), "health__peak"),
    );
    assert.ok(axis && peak);
    const left = Number(axis.getAttribute("x1"));
    const right = Number(axis.getAttribute("x2"));
    return (Number(peak.getAttribute("cx")) - left) / (right - left);
  };
}

test("the time of a board ends at its latest sample, the clock as it may", async () => {
  const peakAt = boardOf(false);
  assert.equal(peakAt(), 1);
  now.value = 150;
  await settled();
  assert.equal(peakAt(), 1);
});

test("of a session that runs, the time of a board runs on to now past its latest sample", async () => {
  const peakAt = boardOf(true);
  assert.ok(Math.abs(peakAt() - 1 / 2) < 0.01);
  now.value = 150;
  await until(() => Math.abs(peakAt() - 2 / 5) < 0.01, "the time run on to the clock");
});

/**
 * A sample of a session's health
 * @param {number} t
 */
const point = (t) => ({ t, memory: 1, cpu: 1 });

/**
 * The stream saying that the session of conversation c runs, with these
 * samples of its health and its latest event, and with it as many more
 * that name the conversation too, each with those samples of its own
 * @param {number[]} times
 * @param {string} [latest]
 * @param {number[][]} [beside]
 */
function streamSays(times, latest = "", beside = []) {
  const runs = [times, ...beside].map((sampled, at) => ({
    id: `r${at}`,
    project: { slug: "p" },
    status: "running",
    conversation: { id: "c" },
    live: { health: sampled.map(point), latest },
  }));
  store.runs.value = /** @type {never} */ ({ runs });
}

/**
 * The stream as it is, and with it a session of that project, in that
 * state, that names another conversation
 * @param {string} project
 * @param {string} status
 */
function withAnother(project, status) {
  const another = { id: "other", project: { slug: project }, status, conversation: { id: "d" } };
  const runs = [another, .../** @type {never[]} */ (store.runs.value?.runs ?? [])];
  store.runs.value = /** @type {never} */ ({ runs });
}

// A trace of conversation c of two samples
const trace = /** @type {never} */ ({
  id: "c",
  tally: { health: { points: [point(10), point(20)], samples: 2, out_of_memory: 0 } },
});

/**
 * The times of the samples of the health of conversation c, as a page
 * that follows it or not shows them, of the trace above unless given one
 * @param {{ follow: boolean, of?: never }} props
 */
function Health({ follow, of = trace }) {
  return h(
    "p",
    null,
    useHealth(of, follow)
      .map((one) => one.t)
      .join(","),
  );
}

test("followed, a conversation's health is its trace's then what the stream said since", async () => {
  streamSays([10, 20, 30]);
  render(h(Health, { follow: true }), page.root);
  assert.equal(page.root.textContent, "10,20,30");
  streamSays([10, 20, 30, 40]);
  await until(() => page.root.textContent === "10,20,30,40", "the newer sample");
});

test("while several sessions that run name it, a conversation's health takes nothing of the stream", async () => {
  // Which is its own is not known, and its trace, read before the other
  // had a reading, does not say they ran at once yet: none of the
  // points of either, for the tab or the timeline
  streamSays([10, 20, 30], "", [[25, 35]]);
  render(h(Health, { follow: true }), page.root);
  assert.equal(page.root.textContent, "10,20");
  // The other over, the one that names it alone is its own
  streamSays([10, 20, 30]);
  await until(() => page.root.textContent === "10,20,30", "the one session's samples");
});

test("next to another session of its project that runs, a conversation's health takes nothing of the stream", async () => {
  // A session names the first transcript written in its time, which
  // next to another is not always one it wrote: after /clear in the
  // first, the second names the first's conversation, alone
  streamSays([25, 35]);
  withAnother("p", "running");
  render(h(Health, { follow: true }), page.root);
  assert.equal(page.root.textContent, "10,20");
  // Not next to one that is over, nor to one of another project
  streamSays([25, 35]);
  withAnother("p", "over");
  withAnother("q", "running");
  await until(() => page.root.textContent === "10,20,25,35", "the one session's samples");
});

test("of sessions that ran at once before, the one that runs alone now is drawn as the stream says", () => {
  // What its trace says of sessions at once is of any of its time, and
  // of its points alone: the conversation carried on in one session
  const atOnce = /** @type {never} */ ({
    id: "c",
    tally: { health: { points: [], samples: 0, out_of_memory: 0, at_once: true } },
  });
  streamSays([2010, 2040]);
  render(h(Health, { follow: true, of: atOnce }), page.root);
  assert.equal(page.root.textContent, "2010,2040");
});

test("followed, a conversation's health is drawn again for a newer sample alone", async () => {
  streamSays([10, 20, 30]);
  render(h(Health, { follow: true }), page.root);
  page.restart();
  streamSays([10, 20, 30], "an event of its session");
  await settled();
  assert.equal(page.drawn.get("Health") ?? 0, 0);
});

test("not followed, a conversation's health holds still with what the stream had said", async () => {
  streamSays([10, 20, 30]);
  render(h(Health, { follow: true }), page.root);
  render(h(Health, { follow: false }), page.root);
  streamSays([10, 20, 30, 40]);
  await settled();
  assert.equal(page.root.textContent, "10,20,30");
});

/**
 * A program of the tree
 * @param {number} up
 * @param {number} t
 * @param {number | null} ran
 * @param {string} name
 */
const program = (up, t, ran, name) => ({
  i: t,
  up,
  t,
  ran,
  name,
  line: name,
  exit: "",
  failed: false,
  call: "",
  opened: [],
  opens: 0,
});

test("a row is made of each measure the samples have, with its peak, latest value and limit", () => {
  const rows = rowsOf([
    sample(0, { memory: GIB, memory_limit: 4 * GIB, cpu: 50, cpus: 2 }),
    sample(30, { memory: 3 * GIB, memory_limit: 4 * GIB, cpu: 120, cpus: 2 }),
    sample(60, { memory: 2 * GIB, memory_limit: 4 * GIB, cpu: null, cpus: 2 }),
  ]);
  assert.deepEqual(
    rows.map((row) => row.measure.key),
    ["memory", "cpu"],
  );
  const [memory, cpu] = rows;
  assert.deepEqual(memory?.peak, [30, 3 * GIB]);
  assert.deepEqual(memory?.last, [60, 2 * GIB]);
  assert.equal(memory?.limit, 4 * GIB);
  // A quota of two CPUs is 200% of one
  assert.equal(cpu?.limit, 200);
  assert.deepEqual(cpu?.last, [30, 120]);
});

test("waiting for memory is a row once the sandbox waited at all", () => {
  assert.equal(rowsOf([sample(0, { stalled: 0 }), sample(30, { stalled: 0 })]).length, 0);
  const [row] = rowsOf([sample(0, { stalled: 0 }), sample(30, { stalled: 12 })]);
  assert.equal(row?.measure.key, "stalled");
  assert.equal(row?.limit, 100);
});

test("a row is scaled to what it reached, and to its limit where that is near", () => {
  // 400 MB of 16 GB: the limit would leave a flat line, it is not drawn
  const far = scaleOf(400 * 2 ** 20, 16 * GIB, memoryUnit);
  assert.equal(far.limitShown, false);
  assert.ok(far.yMax >= 400 * 2 ** 20 && far.yMax < GIB);
  // 2.5 GB of 4 GB: drawn up to the limit
  const near = scaleOf(2.5 * GIB, 4 * GIB, memoryUnit);
  assert.equal(near.limitShown, true);
  assert.equal(near.yMax, 4 * GIB);
  assert.deepEqual(scaleOf(0, null).ticks, [0, 1]);
});

test("a value is near its limit past three quarters of it and at it past 90%", () => {
  assert.equal(levelOf(70, 100), 0);
  assert.equal(levelOf(75, 100), 1);
  assert.equal(levelOf(95, 100), 2);
  assert.equal(levelOf(1e9, null), 0);
});

test("the colours of a row change sharply where its levels start, up to its top", () => {
  assert.deepEqual(levelStops(100, 100), [
    { offset: 0, level: 0 },
    { offset: 0.75, level: 0 },
    { offset: 0.75, level: 1 },
    { offset: 0.9, level: 1 },
    { offset: 0.9, level: 2 },
    { offset: 1, level: 2 },
  ]);
  // A limit past the top: one colour all the way
  assert.deepEqual(levelStops(1000, 100), [
    { offset: 0, level: 0 },
    { offset: 1, level: 0 },
  ]);
  assert.deepEqual(levelStops(null, 100), [
    { offset: 0, level: 0 },
    { offset: 1, level: 0 },
  ]);
});

test("a line is cut where no sample came, and the axis folds what is between", () => {
  /** @type {[number, number][]} */
  const values = [
    [0, 1],
    [30, 2],
    [60, 3],
    [1000, 4],
    [1030, 5],
  ];
  assert.deepEqual(
    segmentsOf(values, 120).map((part) => part.length),
    [3, 2],
  );
  assert.deepEqual(
    spansOf(
      values.map(([t]) => t),
      120,
    ),
    [
      [0, 60],
      [1000, 1030],
    ],
  );
});

test("a zoomed line is cut at the edges at the values it has there", () => {
  assert.deepEqual(
    within(
      [
        [0, 0],
        [10, 10],
        [20, 0],
      ],
      5,
      15,
    ),
    [
      [5, 5],
      [10, 10],
      [15, 5],
    ],
  );
});

test("a line of more samples than pixels keeps the lowest and highest of each", () => {
  /** @type {[number, number][]} */
  const values = Array.from({ length: 100 }, (_, t) => [t, t === 42 ? 99 : t % 2]);
  // Ten samples a pixel
  const kept = thinned(values, (t) => t / 10);
  assert.ok(kept.length <= 20);
  assert.ok(kept.some(([t, v]) => t === 42 && v === 99));
  assert.ok(kept.every(([t], place) => place === 0 || t > (kept[place - 1]?.[0] ?? -1)));
  // One a pixel: as it is
  assert.equal(thinned(values, (t) => t).length, 100);
});

test("of a sample's span, the programs that ran with nothing under them, not those at the top", () => {
  const programs = [
    program(-1, 0, null, "docker-init"),
    program(0, 1, null, "claude"),
    program(1, 100, 50, "bash"),
    program(2, 101, 40, "pytest"),
    program(1, 200, 5, "git"),
    program(1, 300, null, "npm"),
  ];
  programs[0].up = null;
  const tree = treeOf(programs);
  const names = (/** @type {number} */ from, /** @type {number} */ to) =>
    runningIn(tree, from, to, 400).map((one) => one.name);
  assert.deepEqual(names(110, 130), ["pytest"]);
  // bash outlives pytest: from 141 it ran alone
  assert.deepEqual(names(145, 148), ["bash"]);
  assert.deepEqual(names(150, 210), ["git", "bash"]);
  assert.deepEqual(names(250, 260), []);
  // Of one whose end is not known, to the end of what is known
  assert.deepEqual(names(390, 400), ["npm"]);
});

test("programs of one call alike are told as one, with how many ran", () => {
  /** @param {string} call @param {string} line @param {boolean} failed */
  const ran = (call, line, failed = false) => ({
    ...program(1, 0, 1, line.split(" ")[0] ?? ""),
    call,
    line,
    failed,
  });
  const told = alikeOf([
    ran("c1", "python3 -c work"),
    ran("c1", "git status"),
    ran("c1", "python3 -c work", true),
    ran("c2", "python3 -c work"),
    ran("c1", "python3 -c work"),
  ]);
  assert.deepEqual(
    told.map(({ one, times, failed }) => [one.call, one.line, times, failed]),
    [
      ["c1", "python3 -c work", 3, true],
      ["c1", "git status", 1, false],
      ["c2", "python3 -c work", 1, false],
    ],
  );
});
