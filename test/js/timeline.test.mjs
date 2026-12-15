// The timeline of a conversation (components/timeline.js): the spans of
// what happened joined, the axis folding the pauses, its times, the lanes
// of the tools and subagents, what a pointer points and where it leads.

import assert from "node:assert/strict";
import { test } from "node:test";
import {
  across,
  activity,
  axisLabels,
  cutSaid,
  FOLD,
  foldedAxis,
  healthWithin,
  LABEL,
  lanesOf,
  modelNameOf,
  pointedAt,
  pointedHref,
  pointedSaid,
  runOn,
  timelineSaid,
  timeTicks,
  turnZoom,
  turnsIn,
  turnsSaid,
} from "/assets/js/components/timeline.js";
import { turnQuery } from "/assets/js/filters.js";

const NOTHING = {
  schema: 1,
  made: 0,
  start: 1000,
  end: 2000,
  calls: [],
  steps: [],
  models: [],
  net: [],
  marks: [],
  counted: { calls: 0, steps: 0, models: 0, net: 0, marks: 0 },
  turns: [],
};

/**
 * A call of a tool, Claude's own unless of a subagent
 * @param {number} t
 * @param {number} seconds
 * @param {string} tool
 * @param {object} [more]
 */
const call = (t, seconds, tool, more = {}) => ({
  t,
  seconds,
  tool,
  lane: "",
  failed: false,
  running: false,
  i: t,
  link: String(t),
  line: `$ ${tool}`,
  ...more,
});

test("what happened is joined where it meets, a moment its own span", () => {
  const answer = {
    ...NOTHING,
    turns: [{ n: 1, start: 1000, took: 100, prompt: "go" }],
    calls: [call(1050, 80, "Bash"), call(1500, 5, "Read")],
    net: [{ t: 1600, host: "a", failed: false, i: 9, link: "n1" }],
  };
  assert.deepEqual(activity(answer), [
    [1000, 1130],
    [1500, 1505],
    [1600, 1600],
  ]);
});

test("a call said to run past the timeline's end is drawn to its end, or to its last line", () => {
  // A result the session dated in the year 8000
  const ahead = { ...NOTHING, calls: [call(1500, 188491306414.2, "SlowTool")] };
  assert.deepEqual(activity(ahead), [[1500, 2000]]);
  const turned = { ...ahead, turns: [{ n: 1, start: 1000, took: 188491306914.2, prompt: "go" }] };
  assert.deepEqual(activity(turned), [[1000, 2000]]);
  const axis = foldedAxis(activity(turned), null, 0, 1000);
  assert.deepEqual([axis.from, axis.to], [1000, 2000]);
  assert.equal(axis.x(1500), 500);
  // The last call, whose result came after the last event, runs to when
  // its line was written
  const last = { ...NOTHING, end: 1500, calls: [call(1500, 60, "Bash")] };
  assert.deepEqual(activity(last, 1560), [[1500, 1560]]);
  assert.deepEqual(activity(ahead, 2100), [[1500, 2100]]);
  // A timeline that says no first or last event bounds nothing
  assert.deepEqual(activity({ ...NOTHING, start: null, end: null, calls: [call(5, 2, "Read")] }), [
    [5, 7],
  ]);
});

test("a session that runs has its timeline run on to now, what still runs with it", () => {
  const answer = {
    ...NOTHING,
    end: 1200,
    turns: [
      { n: 1, start: 1000, took: 50, prompt: "go", running: false },
      { n: 2, start: 1100, took: 100, prompt: "build", running: true },
    ],
    calls: [call(1110, 20, "Read"), call(1150, 50, "Bash", { running: true })],
  };
  const on = runOn(answer, 1500);
  assert.equal(on.end, 1500);
  // The call whose result has not come, and its turn with it
  assert.deepEqual(
    on.calls.map((one) => one.seconds),
    [20, 350],
  );
  assert.deepEqual(
    on.turns.map((turn) => turn.took),
    [50, 400],
  );
  // The axis ends at now, the last moments before it a run of their own
  // where nothing happened since a pause before them
  assert.deepEqual(activity(on, null, true).at(-1), [1100, 1500]);
  // Where nothing runs, the turns stay as they were
  const done = answer.turns.map((turn) => ({ ...turn, running: false }));
  const idle = runOn({ ...answer, turns: done, calls: [call(1110, 20, "Read")] }, 1500);
  assert.deepEqual(
    idle.turns.map((turn) => turn.took),
    [50, 100],
  );
  const spans = activity(idle, null, true);
  assert.deepEqual(spans.at(-1), [1494, 1500]);
  const axis = foldedAxis(spans, null, 0, 1000);
  assert.equal(axis.to, 1500);
  assert.equal(axis.folds.length, 1);
  // As made, of a time not past its end
  assert.equal(runOn(answer, 1200), answer);
  assert.equal(runOn({ ...answer, end: null }, 1500).end, null);
});

test("an axis says how many pixels a second of what happened is", () => {
  assert.equal(foldedAxis([[0, 1200]], null, 0, 120).scale, 0.1);
  assert.equal(foldedAxis([[0, 1200]], null, 0, 0).scale, 0);
});

test("a pause past a minute is folded to a narrow gap, the runs as wide as they were long", () => {
  const axis = foldedAxis(
    [
      [0, 100],
      [130, 200],
      [3800, 3900],
    ],
    null,
    10,
    1000,
  );
  // The pause of 30 seconds is kept, the hour is folded
  assert.equal(axis.runs.length, 2);
  assert.equal(axis.folds.length, 1);
  assert.equal(axis.folds[0]?.seconds, 3600);
  assert.equal(axis.x(0), 10);
  assert.ok(Math.abs(axis.x(3900) - 1010) < 1e-9);
  // 300 seconds over the 1000 pixels less the fold's, 200 then 100
  const scale = (1000 - FOLD.width) / 300;
  assert.ok(Math.abs(axis.x(200) - (10 + 200 * scale)) < 1e-9);
  assert.ok(Math.abs(axis.x(3800) - (10 + 200 * scale + FOLD.width)) < 1e-9);
  // A time in the fold is drawn across it, and the place is read back
  const middle = axis.x(2000);
  assert.ok(middle > axis.x(200) && middle < axis.x(3800));
  for (const t of [0, 50, 150, 3850, 3900])
    assert.ok(Math.abs(axis.t(axis.x(t)) - t) < 1e-6, String(t));
});

test("a zoom runs edge to edge, the pauses within it folded still", () => {
  const spans = /** @type {[number, number][]} */ ([
    [0, 100],
    [500, 600],
  ]);
  const axis = foldedAxis(spans, [50, 560], 0, 500);
  assert.equal(axis.from, 50);
  assert.equal(axis.to, 560);
  assert.equal(axis.folds.length, 1);
  assert.equal(axis.x(50), 0);
  assert.equal(axis.x(560), 500);
});

test("a line through knots gives the value between the two either side, none past its ends", () => {
  const knots = /** @type {[number, number][]} */ ([
    [0, 10],
    [10, 20],
    [10, 20],
    [30, 0],
  ]);
  assert.equal(across(knots, 0), 10);
  assert.equal(across(knots, 5), 15);
  assert.equal(across(knots, 10), 20);
  assert.equal(across(knots, 20), 10);
  assert.equal(across(knots, -1), null);
  assert.equal(across(knots, 31), null);
  assert.equal(across([], 1), null);
});

test("a lone moment between pauses is drawn with some width", () => {
  const axis = foldedAxis(
    [
      [0, 100],
      [1000, 1000],
    ],
    null,
    0,
    800,
  );
  const last = axis.runs.at(-1);
  assert.ok(last && last.x1 - last.x0 > 0);
});

test("the axis names round times, as far apart as there is room for", () => {
  const axis = foldedAxis([[1000, 1600]], null, 0, 600);
  const ticks = timeTicks(axis);
  assert.ok(ticks.length >= 2);
  for (const t of ticks) assert.equal(t % 60, 0, String(t));
  for (let place = 1; place < ticks.length; place += 1) {
    const at = /** @type {number} */ (ticks[place]);
    const before = /** @type {number} */ (ticks[place - 1]);
    assert.ok(axis.x(at) - axis.x(before) >= LABEL.room);
  }
});

test("a tool Claude's calls took the longest in has a lane, the others share one, a subagent has its own", () => {
  const tools = ["A", "B", "C", "D", "E", "F", "G", "H", "I"];
  const answer = {
    ...NOTHING,
    turns: [{ n: 1, start: 1000, took: 10, prompt: "go" }],
    steps: [{ t: 1001, lane: "" }],
    calls: [
      ...tools.map((tool, place) => call(1000 + place, 10 - place, tool)),
      call(1002, 1, "Read", { lane: "a2", link: "a2.1" }),
      call(1003, 1, "Grep", { lane: "a10", link: "a10.1" }),
    ],
    net: [{ t: 1005, host: "a", failed: true, i: 3, link: "n1" }],
  };
  const agents = [{ link: "a2", kind: "Explore" }];
  const { lanes, laneOf } = lanesOf(answer, /** @type {never} */ (agents), true);
  assert.deepEqual(
    lanes.map((lane) => lane.name),
    [
      "turns",
      "model",
      "A",
      "B",
      "C",
      "D",
      "E",
      "F",
      "G",
      "2 more tools",
      "a2 Explore",
      "a10",
      "net",
      "memory",
      "cpu",
    ],
  );
  assert.equal(laneOf(call(1, 1, "A")), "tool:A");
  assert.equal(laneOf(call(1, 1, "I")), "tool:*");
  assert.equal(laneOf(call(1, 1, "Read", { lane: "a2" })), "agent:a2");
});

test("a pointer points the nearest of what is drawn on its lane, the narrowest of those it is over", () => {
  const drawn = [
    { lane: 1, x0: 10, x1: 100, t: 1, kind: "call", of: call(1, 9, "Agent") },
    { lane: 1, x0: 40, x1: 42, t: 2, kind: "call", of: call(2, 1, "Read") },
    { lane: 2, x0: 40, x1: 42, t: 3, kind: "call", of: call(3, 1, "Bash") },
  ];
  assert.equal(pointedAt(/** @type {never} */ (drawn), 1, 41)?.of.tool, "Read");
  assert.equal(pointedAt(/** @type {never} */ (drawn), 1, 60)?.of.tool, "Agent");
  assert.equal(pointedAt(/** @type {never} */ (drawn), 1, 103)?.of.tool, "Agent");
  assert.equal(pointedAt(/** @type {never} */ (drawn), 1, 120), null);
  assert.equal(pointedAt(/** @type {never} */ (drawn), 3, 41), null);
});

test("a call leads to it in the events, a mark to those of its kind in its turn, a turn is zoomed in on", () => {
  const turns = [
    { n: 1, start: 1000, took: 10, prompt: "go" },
    { n: 2, start: 2000, took: 10, prompt: "on" },
  ];
  /** @param {object} pointed */
  const href = (pointed) => pointedHref(/** @type {never} */ (pointed), turns, "api", "c1");
  assert.equal(
    href({ kind: "call", of: call(1, 1, "Bash", { link: "a2.7" }) }),
    "#/projects/api/conversations/c1?q=link%3Aa2.7&tab=events",
  );
  assert.equal(
    href({ kind: "net", of: { link: "n3" } }),
    "#/projects/api/conversations/c1?q=link%3An3&tab=events",
  );
  assert.equal(href({ kind: "turn", of: turns[1] }), null);
  assert.deepEqual(turnZoom({ n: 1, start: 1000, took: 100, prompt: "" }), [998, 1102]);
  assert.equal(
    href({ kind: "mark", of: { t: 2005, kind: "api", i: 12 } }),
    "#/projects/api/conversations/c1?q=turn%3A2+what%3Aapi&tab=events",
  );
  assert.equal(href({ kind: "step", of: { t: 1 } }), null);
});

test("a zoom links to the events of the turns it shows some of", () => {
  const turns = [
    { n: 1, start: 1000, took: 100, prompt: "" },
    { n: 2, start: 2000, took: 50, prompt: "" },
    { n: 3, start: 3000, took: 10, prompt: "" },
  ];
  assert.deepEqual(turnsIn(turns, turnZoom(turns[0])), [1]);
  assert.deepEqual(turnsIn(turns, [1050, 2010]), [1, 2]);
  assert.deepEqual(turnsIn(turns, [1200, 1900]), []);
  assert.equal(turnsSaid([1]), "events of turn 1");
  assert.equal(turnsSaid([1, 2]), "events of turns 1-2");
});

test("a zoom over a thousand turns links to them as one range, and says so", () => {
  const turns = Array.from({ length: 1200 }, (_, at) => ({
    n: at + 1,
    start: 1000 + at * 10,
    took: 5,
    prompt: "",
  }));
  const zoomed = turnsIn(turns, [1000, 1000 + 998 * 10 + 5]);
  assert.equal(zoomed.length, 999);
  assert.equal(turnQuery(...zoomed), "turn:1-999");
  assert.equal(turnsSaid(zoomed), "events of turns 1-999");
  assert.equal(turnsSaid([1, 2, 3, 5, 9, 10]), "events of turns 1-3, 5, 9-10");
});

test("the tooltip says a call's tool, its subagent, when it started, how long it ran and its line", () => {
  const said = pointedSaid(
    /** @type {never} */ ({
      kind: "call",
      of: call(1000, 2.5, "Read", { lane: "a2", failed: true }),
    }),
    1000,
    1100,
    true,
  );
  assert.equal(said.title, "Read of a2, failed");
  assert.equal(said.tone, "critical");
  assert.deepEqual(
    said.rows.map(([name]) => name),
    ["started", "took", ""],
  );
  assert.equal(said.rows[1]?.[1], "2.5s");
  const running = pointedSaid(
    /** @type {never} */ ({ kind: "call", of: call(1000, 4, "Bash", { running: true }) }),
    1000,
    1100,
    true,
  );
  assert.equal(running.rows[1]?.[0], "running for");
  // Of a session that is over, it never had a result
  const over = pointedSaid(
    /** @type {never} */ ({ kind: "call", of: call(1000, 4, "Bash", { running: true }) }),
    1000,
    1100,
    false,
  );
  assert.equal(over.rows[1]?.[0], "no result after");
});

test("a step says the model that took it, a run of a model when it ran and for how many steps", () => {
  const step = pointedSaid(
    /** @type {never} */ ({ kind: "step", of: { t: 1000, model: "claude-opus-5-5" } }),
    1000,
    1100,
    true,
  );
  assert.deepEqual(step.rows[1], ["model", "claude-opus-5-5"]);
  const unnamed = pointedSaid(
    /** @type {never} */ ({ kind: "step", of: { t: 1000 } }),
    1000,
    1100,
    true,
  );
  assert.equal(unnamed.rows.length, 1);
  const run = pointedSaid(
    /** @type {never} */ ({
      kind: "model",
      of: {
        lane: "",
        model: "claude-sonnet-5-5",
        start: 1000,
        end: 1060,
        steps: 1200,
        after: true,
      },
    }),
    1000,
    1100,
    true,
  );
  assert.equal(run.title, "claude-sonnet-5-5");
  assert.deepEqual(
    run.rows.map(([name]) => name),
    ["from", "to", "steps"],
  );
  assert.equal(run.rows[2]?.[1], "1,200");
  // A run is named short on its band: every model is of the one family
  assert.equal(modelNameOf("claude-opus-5-5"), "opus-5-5");
  assert.equal(modelNameOf("gpt-x"), "gpt-x");
});

test("a long conversation's timeline says the first of what it draws, of each kind cut", () => {
  const cut = {
    ...NOTHING,
    calls: [call(1000, 1, "Bash")],
    net: [{ t: 1005, host: "a", failed: false, i: 3, link: "n1" }],
    counted: { calls: 1, steps: 0, net: 4001, marks: 0 },
  };
  assert.equal(cutSaid(cut), "the first 1 of 4,001 connections are drawn");
  assert.equal(
    cutSaid({ ...cut, counted: { ...cut.counted, calls: 5000 } }),
    "the first 1 of 5,000 calls and the first 1 of 4,001 connections are drawn",
  );
  assert.equal(cutSaid({ ...cut, counted: { calls: 1, steps: 0, net: 1, marks: 0 } }), "");
});

test("what the timeline holds is said in a line", () => {
  const answer = {
    ...NOTHING,
    calls: [call(1000, 1, "Bash", { failed: true }), call(1001, 1, "Read")],
    net: [{ t: 1005, host: "a", failed: true, i: 3, link: "n1" }],
    counted: { calls: 2, steps: 0, net: 1, marks: 0 },
  };
  const said = timelineSaid(answer, 1000, 1100);
  assert.match(said, /2 calls, 1 failed, 1 connection, 1 refused$/);
});

test("a measure of the health runs edge to edge, as it was between the samples either side", () => {
  const points = [
    { t: 0, memory: 100 },
    { t: 10, memory: 200 },
    { t: 20, memory: null },
    { t: 30, memory: 400 },
  ];
  const memory = (/** @type {{ memory: number | null }} */ point) => point.memory;
  assert.deepEqual(healthWithin(/** @type {never} */ (points), memory, 5, 20), [
    [5, 150],
    [10, 200],
    [20, 300],
  ]);
  assert.deepEqual(healthWithin(/** @type {never} */ (points), memory, 0, 10), [
    [0, 100],
    [10, 200],
  ]);
  // Past the samples, none is made up
  assert.deepEqual(healthWithin(/** @type {never} */ (points), memory, 25, 50), [
    [25, 350],
    [30, 400],
  ]);
});

test("the axis names no label over another or past its edges, the longest pauses first", () => {
  // Eleven runs of a minute between pauses of two to twelve minutes
  /** @type {[number, number][]} */
  const spans = [];
  for (let place = 0, at = 0; place < 11; place += 1) {
    spans.push([at, at + 60]);
    at += 60 + 120 + place * 60;
  }
  const axis = foldedAxis(spans, null, 100, 300);
  const said = (/** @type {number} */ t) => `t${t}`.padEnd(8, "0");
  const { folds, ticks } = axisLabels(axis, said, 408);
  assert.ok(folds.length > 0 && folds.length < axis.folds.length);
  // The longest pause, the last, is named
  assert.equal(folds.at(-1)?.fold.seconds, Math.max(...axis.folds.map((fold) => fold.seconds)));
  const boxes = [
    ...folds.map(({ fold, said }) => [fold.x + fold.width / 2, said.length]),
    ...ticks.map(({ t, said }) => [axis.x(t), said.length]),
  ]
    .map(([x, letters]) => [x - (letters * LABEL.letter) / 2, x + (letters * LABEL.letter) / 2])
    .sort((one, other) => one[0] - other[0]);
  for (const [from, to] of boxes) assert.ok(from >= 0 && to <= 408);
  for (let place = 1; place < boxes.length; place += 1)
    assert.ok(boxes[place][0] >= boxes[place - 1][1] + LABEL.gap, String(place));
});
