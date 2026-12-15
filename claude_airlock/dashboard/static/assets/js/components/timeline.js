// The timeline of a conversation, as GET .../timeline says it (see
// timeline.py): time runs across, each turn a band from its prompt to
// what Claude did last in it, the model's steps ticks under it, and each
// call a bar from when it started for as long as it ran, Claude's own on
// a lane of its tool and a subagent's on a lane of its own. Under them,
// the connections opened and the sandbox's memory and CPU, for what ran
// to be seen beside what it used. What failed is red, what has no result
// is hatched: it runs still, of a session that runs. A pause longer than
// FOLD.after, as between turns, is folded to a narrow gap that says how
// long it was. Of a session that runs, followed, it runs on to now with
// the clock, what still runs with it (see runOn).
//
// Dragging across it, or a click on a turn, zooms in on that time, with
// a link to the events of the turns it shows. A pointer over what is
// drawn says what it is and a click leads to its events. With the focus
// on it, the arrow keys go from one turn, mark, call or connection to the
// next and Enter does what a click does, Escape lets go of it, then
// zooms out.

import { h } from "preact";
import { useMemo, useRef, useState } from "preact/hooks";
import { useComputed } from "@preact/signals";
import { now } from "../clock.js";
import { cx, keyStep, stepped } from "../dom.js";
import * as fmt from "../format.js";
import { useWidth } from "../hooks.js";
import { go, link } from "../router.js";
import { areaPath, LegendItem, placeIn, Tooltip } from "./chart.js";
import { followQuery, turnQuery, turnRanges } from "../filters.js";

/** @import { HealthPoint, TimelineAnswer, TimelineCall, TimelineConnection, TimelineMark, TimelineModel, TimelineTurn, TraceAgent } from "../types" */

// The folding of the pauses: one longer than after seconds is folded to
// width pixels, all of them taking share of the drawing's width at most
export const FOLD = Object.freeze({ after: 60, width: 32, share: 0.3 });
// The least a run of what happened is drawn as, in seconds, so a lone
// moment between pauses has some width
const LEAST_RUN = 6;
// The sizes of the drawing, in pixels: the column of the names of the
// lanes, narrower under narrow, each name nameX in and nameEnd short of
// the plot in letters so wide; the room right of the plot and its least
// width; a lane, a bar on it and a connection's tick; a lane of the
// sandbox's health; the axis, its labels rise over its foot
const SIZE = Object.freeze({
  names: 132,
  namesNarrow: 96,
  narrow: 600,
  nameX: 6,
  nameEnd: 4,
  letter: 6.5,
  right: 8,
  leastPlot: 40,
  lane: 18,
  bar: 10,
  tick: 2,
  healthLane: 30,
  axis: 20,
  labelRise: 6,
});
// The pointer: the least a bar is drawn as, how far off it a pointer
// still points it, and how far a drag goes before it zooms rather than
// clicks
const POINTER = Object.freeze({ leastBar: 2, near: 4, leastDrag: 6 });
// How far either side of its moment what is drawn at one reaches, for a
// pointer, by its kind
const REACH = Object.freeze({ mark: 3, step: 1, net: 2, health: 1 });
// The labels of the axis: the least room between two times, the width of
// a letter of them and the least gap between two
export const LABEL = Object.freeze({ room: 96, letter: 6.8, gap: 12 });
// The room on either side of a turn zoomed in on, of its time
const TURN_ROOM = 0.02;
// The least width of a turn that its number is written in
const TURN_NAMED = 24;
// The width it is drawn at before it is measured
const FIRST_WIDTH = 900;
// The room over the peak of the sandbox's memory and CPU on their lanes
const PEAK_ROOM = 1.1;
// The most tools that have a lane of their own, those Claude's calls took
// the longest in, the others sharing one
const TOOL_LANES = 8;
// What the lane of the other tools is keyed by
const OTHER_TOOLS = "tool:*";
// Round steps between the times of the axis, in seconds
const STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 21600, 43200, 86400];
// What each mark says
const MARK_SAID = Object.freeze({
  prompt: "prompt",
  compact: "compaction",
  api: "error of the API",
  stopped: "stopped by the user",
});
// What the timeline draws the first of in a long conversation, the
// others counted, and what one of each is called
const DRAWN_FIRST = Object.freeze({
  calls: "call",
  steps: "step",
  net: "connection",
  marks: "mark",
});

/**
 * A lane: what keys it, what it is named and what it draws
 * @typedef {{ key: string, name: string, title: string, kind: "turns" | "model" | "tool" | "agent" | "net" | "memory" | "cpu" }} Lane
 */

// The lanes that are the same in every timeline that has what they draw
const LANES = Object.freeze({
  turns: /** @type {Lane} */ ({
    key: "turns",
    name: "turns",
    title: "each turn, from its prompt to what Claude did last in it",
    kind: "turns",
  }),
  model: /** @type {Lane} */ ({
    key: "model",
    name: "model",
    title: "each step of the model's, as its answer came, over the model that took it",
    kind: "model",
  }),
  net: /** @type {Lane} */ ({
    key: "net",
    name: "net",
    title: "each connection opened, or refused",
    kind: "net",
  }),
  memory: /** @type {Lane} */ ({
    key: "memory",
    name: "memory",
    title: "the sandbox's memory, up to its peak",
    kind: "memory",
  }),
  cpu: /** @type {Lane} */ ({
    key: "cpu",
    name: "cpu",
    title: "the sandbox's CPU, up to its peak",
    kind: "cpu",
  }),
});

/**
 * A run of what happened between folded pauses, from when to when, and
 * where it is drawn
 * @typedef {{ from: number, to: number, x0: number, x1: number }} Run
 */

/**
 * A folded pause, where it is drawn and how long it was
 * @typedef {{ x: number, width: number, seconds: number }} Fold
 */

/**
 * Something drawn that a pointer can point: what keys it among them, what
 * it is and where
 * @typedef {{ key: string, lane: number, x0: number, x1: number, t: number }} Placed
 * @typedef {Placed & ({ kind: "call", of: TimelineCall }
 *   | { kind: "net", of: TimelineConnection }
 *   | { kind: "turn", of: TimelineTurn }
 *   | { kind: "mark", of: TimelineMark }
 *   | { kind: "step", of: { t: number, model?: string | null } }
 *   | { kind: "model", of: TimelineModel & { after: boolean } }
 *   | { kind: "health", of: HealthPoint })} Pointed
 */

/**
 * The spans of time something happened in, in order and joined where
 * they meet: the turns, the calls, and the steps, connections and marks,
 * each a moment. Each within the timeline's first event and its last, or
 * when its transcript was last written where that is later, as a call
 * whose result came last ran to it: a call's time is the session's to
 * write, and one said to run thousands of years would have the axis run
 * that far, all else drawn in its first pixels. Of a timeline that runs
 * on (see runOn), its last LEAST_RUN seconds are a span of their own, so
 * that the axis ends at its end.
 * @param {TimelineAnswer} answer
 * @param {number | null} [written] When its transcript was last written
 * @param {boolean} [runsOn] Whether it runs on to now
 * @returns {[number, number][]}
 */
export function activity(answer, written = null, runsOn = false) {
  const start = answer.start ?? -Infinity;
  const ends = [answer.end, written].filter(fmt.isNumber);
  const end = ends.length ? Math.max(...ends) : Infinity;
  /**
   * @param {number} from
   * @param {number} to
   * @returns {[number, number]}
   */
  const within = (from, to) => [
    Math.min(end, Math.max(start, from)),
    Math.min(end, Math.max(start, to)),
  ];
  const spans = [
    ...answer.turns.map((turn) => within(turn.start, turn.start + turn.took)),
    ...answer.calls.map((call) => within(call.t, call.t + call.seconds)),
    ...[...answer.steps, ...answer.net, ...answer.marks].map((one) => within(one.t, one.t)),
    ...(runsOn && fmt.isNumber(answer.end) ? [within(answer.end - LEAST_RUN, answer.end)] : []),
  ];
  spans.sort((a, b) => a[0] - b[0]);
  /** @type {[number, number][]} */
  const joined = [];
  for (const [from, to] of spans) {
    const last = joined.at(-1);
    if (last && from <= last[1]) last[1] = Math.max(last[1], to);
    else joined.push([from, to]);
  }
  return joined;
}

/**
 * How long a turn has worked by a later time than it was read: one a
 * call of which has no result yet, of a session that runs, works on to
 * then, as the timeline and the turns draw it
 * @param {{ start: number, took: number, running: boolean }} turn
 * @param {number} until
 */
export const workedBy = (turn, until) =>
  turn.running ? Math.max(turn.took, until - turn.start) : turn.took;

/**
 * A timeline of a session that runs, as it is at a later time than its
 * answer was made: each call whose result has not come runs on to then,
 * and the last turn with them while a call of it does (see workedBy).
 * The answer as it is of a time not past its end.
 * @param {TimelineAnswer} answer
 * @param {number} until
 * @returns {TimelineAnswer}
 */
export function runOn(answer, until) {
  if (answer.end === null || until <= answer.end) return answer;
  const calls = answer.calls.map((call) =>
    call.running ? { ...call, seconds: Math.max(call.seconds, until - call.t) } : call,
  );
  const last = answer.turns.at(-1);
  const turns = last?.running
    ? [...answer.turns.slice(0, -1), { ...last, took: workedBy(last, until) }]
    : answer.turns;
  return { ...answer, end: until, calls, turns };
}

/**
 * The time a timeline that runs on runs to: now by the dashboard's clock
 * (see clock.js), in steps of the seconds a pixel of the axis last drawn
 * is, so that it is drawn again only as what it draws moves. None of one
 * that does not run on.
 * @param {boolean} runsOn
 * @param {{ readonly current: number }} perPixel
 */
function useUntil(runsOn, perPixel) {
  const stepped = useComputed(() => Math.floor(now.value / perPixel.current) * perPixel.current);
  return runsOn ? stepped.value : null;
}

/**
 * The value at a place on a line through knots, each [place, value] in
 * the order of place: between the two on either side of it, none past
 * either end
 * @param {readonly (readonly [number, number])[]} knots
 * @param {number} at
 */
export function across(knots, at) {
  const after = knots.findIndex(([place]) => place >= at);
  const next = knots[after];
  if (!next) return null;
  if (next[0] === at) return next[1];
  const before = knots[after - 1];
  if (!before) return null;
  return before[1] + ((at - before[0]) / (next[0] - before[0] || 1)) * (next[1] - before[1]);
}

/**
 * The axis of time across so many pixels, from left: the runs of what
 * happened within the zoom, each as wide as it was long, the pauses
 * longer than FOLD.after between them folded. x gives where a time is
 * drawn, a time in a fold across it, t the time drawn at a place, and
 * scale how many pixels a second of a run is.
 * @param {readonly [number, number][]} spans
 * @param {readonly [number, number] | null} zoom
 * @param {number} left
 * @param {number} width
 */
export function foldedAxis(spans, zoom, left, width) {
  const [lo, hi] = zoom ?? [spans[0]?.[0] ?? 0, spans.at(-1)?.[1] ?? 0];
  const within = spans
    .filter(([from, to]) => to >= lo && from <= hi)
    .map(([from, to]) => /** @type {[number, number]} */ ([Math.max(from, lo), Math.min(to, hi)]));
  // A zoom runs edge to edge, what happened in it or not
  if (zoom) (within.unshift([lo, lo]), within.push([hi, hi]));
  /** @type {{ from: number, to: number }[]} */
  const runs = [];
  for (const [from, to] of within) {
    const last = runs.at(-1);
    if (last && from - last.to <= FOLD.after) last.to = Math.max(last.to, to);
    else runs.push({ from, to });
  }
  if (!runs.length) runs.push({ from: lo, to: hi });
  for (const run of runs) {
    const short = LEAST_RUN - (run.to - run.from);
    if (short > 0 && !zoom) ((run.from -= short / 2), (run.to += short / 2));
  }
  const folds = runs.length - 1;
  const foldWidth = folds ? Math.min(FOLD.width, (width * FOLD.share) / folds) : 0;
  const seconds = runs.reduce((sum, run) => sum + (run.to - run.from), 0) || 1;
  const scale = Math.max(0, width - folds * foldWidth) / seconds;
  /** @type {Run[]} */
  const drawn = [];
  /** @type {Fold[]} */
  const gaps = [];
  let at = left;
  runs.forEach((run, place) => {
    if (place) {
      const before = runs[place - 1];
      gaps.push({ x: at, width: foldWidth, seconds: run.from - (before?.to ?? run.from) });
      at += foldWidth;
    }
    const x1 = at + (run.to - run.from) * scale;
    drawn.push({ ...run, x0: at, x1 });
    at = x1;
  });
  const from = drawn[0]?.from ?? lo;
  const to = drawn.at(-1)?.to ?? hi;
  // Each run from its start to its end, a fold the line from the end of
  // the one before it to the start of the next
  /** @type {[number, number][]} */
  const knots = drawn.flatMap((run) => [
    /** @type {[number, number]} */ ([run.from, run.x0]),
    /** @type {[number, number]} */ ([run.to, run.x1]),
  ]);
  const places = knots.map(([time, place]) => /** @type {[number, number]} */ ([place, time]));
  const x0 = drawn[0]?.x0 ?? left;
  const x1 = drawn.at(-1)?.x1 ?? left;
  /** @param {number} t */
  const x = (t) => across(knots, Math.min(to, Math.max(from, t))) ?? left;
  /** @param {number} place */
  const t = (place) => across(places, Math.min(x1, Math.max(x0, place))) ?? lo;
  return { x, t, runs: drawn, folds: gaps, from, to, scale };
}

/** @typedef {ReturnType<typeof foldedAxis>} Axis */

/**
 * The times the axis names, at round steps within the runs drawn, as far
 * apart as LABEL.room at least
 * @param {Axis} axis
 */
export function timeTicks(axis) {
  const least = axis.scale > 0 ? LABEL.room / axis.scale : axis.to - axis.from;
  const step = STEPS.find((one) => one >= least) ?? Math.ceil(least / 86400) * 86400;
  /** @type {number[]} */
  const ticks = [];
  let last = -Infinity;
  for (const run of axis.runs) {
    for (let at = Math.ceil(run.from / step) * step; at <= run.to; at += step) {
      if (axis.x(at) - last >= LABEL.room) {
        ticks.push(at);
        last = axis.x(at);
      }
    }
  }
  return ticks;
}

/**
 * What the axis names, no label over another or past the edges of the
 * drawing, from 0 to end: the length of each pause folded, the longest
 * first, as many as there is room for, then the times timeTicks gives in
 * the room left, each as timeSaid says it
 * @param {Axis} axis
 * @param {(t: number) => string} timeSaid
 * @param {number} end
 */
export function axisLabels(axis, timeSaid, end) {
  /** @type {[number, number][]} */
  const taken = [];
  /**
   * Whether a label centred there has room, taking it if so
   * @param {number} x
   * @param {string} said
   */
  const room = (x, said) => {
    const half = (said.length * LABEL.letter) / 2;
    const from = x - half;
    const to = x + half;
    if (from < 0 || to > end) return false;
    if (taken.some(([left, right]) => from < right + LABEL.gap && to + LABEL.gap > left))
      return false;
    taken.push([from, to]);
    return true;
  };
  const folds = [...axis.folds]
    .sort((one, other) => other.seconds - one.seconds)
    .map((fold) => ({ fold, said: fmt.gap(fold.seconds) }))
    .filter(({ fold, said }) => room(fold.x + fold.width / 2, said))
    .sort((one, other) => one.fold.x - other.fold.x);
  const ticks = timeTicks(axis)
    .map((t) => ({ t, said: timeSaid(t) }))
    .filter(({ t, said }) => room(axis.x(t), said));
  return { folds, ticks };
}

/**
 * The name of a subagent's lane: its number and the kind of agent it is
 * @param {string} number
 * @param {readonly TraceAgent[]} agents
 */
const agentName = (number, agents) => {
  const agent = agents.find((one) => one.link === number);
  return agent?.kind ? `${number} ${agent.kind}` : number;
};

/**
 * The lanes of a timeline, top down, and the lane each call is drawn on:
 * the turns, the model's steps, a lane of each tool Claude's own calls
 * took the longest in and one of the others, a lane of each subagent,
 * the connections, and the sandbox's memory and CPU where it has them
 * @param {TimelineAnswer} answer
 * @param {readonly TraceAgent[]} agents
 * @param {boolean} healthy
 */
export function lanesOf(answer, agents, healthy) {
  /** @type {Map<string, number>} */
  const took = new Map();
  /** @type {Set<string>} */
  const subagents = new Set();
  for (const call of answer.calls) {
    if (call.lane) subagents.add(call.lane);
    else took.set(call.tool, (took.get(call.tool) ?? 0) + Math.max(call.seconds, 0.001));
  }
  const ranked = [...took.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  const own = ranked.slice(0, ranked.length > TOOL_LANES ? TOOL_LANES - 1 : TOOL_LANES);
  const others = ranked.length - own.length;
  /** @type {Lane[]} */
  const lanes = [];
  if (answer.turns.length || answer.marks.length) lanes.push(LANES.turns);
  if (answer.steps.some((step) => !step.lane)) lanes.push(LANES.model);
  for (const [tool] of own) {
    lanes.push({
      key: `tool:${tool}`,
      name: tool,
      title: `Claude's calls of ${tool}`,
      kind: "tool",
    });
  }
  if (others) {
    lanes.push({
      key: OTHER_TOOLS,
      name: `${fmt.count(others)} more tools`,
      title: "Claude's calls of the other tools",
      kind: "tool",
    });
  }
  for (const link of [...subagents].sort((a, b) => fmt.agentNumber(a) - fmt.agentNumber(b))) {
    lanes.push({
      key: `agent:${link}`,
      name: agentName(link, agents),
      title: `the calls of subagent ${link}`,
      kind: "agent",
    });
  }
  if (answer.net.length) lanes.push(LANES.net);
  if (healthy) lanes.push(LANES.memory, LANES.cpu);
  const owned = new Set(own.map(([tool]) => tool));
  /** @param {TimelineCall} call */
  const laneOf = (call) =>
    call.lane ? `agent:${call.lane}` : owned.has(call.tool) ? `tool:${call.tool}` : OTHER_TOOLS;
  return { lanes, laneOf };
}

/**
 * Whether a lane draws the sandbox's health
 * @param {Lane} lane
 */
const isHealth = (lane) => lane.kind === "memory" || lane.kind === "cpu";

/** @param {Lane} lane */
const laneHeight = (lane) => (isHealth(lane) ? SIZE.healthLane : SIZE.lane);

/**
 * Where each lane is drawn, from the top, and how high they all are
 * @param {readonly Lane[]} lanes
 */
function laneTops(lanes) {
  /** @type {number[]} */
  const tops = [];
  let at = 0;
  for (const lane of lanes) {
    tops.push(at);
    at += laneHeight(lane);
  }
  return { tops, height: at };
}

/**
 * The turn a moment is in, the last that started by then
 * @param {readonly TimelineTurn[]} turns
 * @param {number} t
 */
const turnAt = (turns, t) => turns.filter((turn) => turn.start <= t).at(-1);

/**
 * The numbers of the turns a zoom shows some of
 * @param {readonly TimelineTurn[]} turns
 * @param {readonly [number, number]} zoom
 */
export const turnsIn = (turns, [from, to]) =>
  turns.filter((turn) => turn.start <= to && turn.start + turn.took >= from).map((turn) => turn.n);

/**
 * The time a turn is zoomed in on: all of it, with a little room on
 * either side
 * @param {TimelineTurn} turn
 * @returns {[number, number]}
 */
export function turnZoom(turn) {
  const room = Math.max(1, turn.took * TURN_ROOM);
  return [turn.start - room, turn.start + turn.took + room];
}

/**
 * Where something pointed leads in the events, none for what has no
 * event of its own
 * @param {Pointed} pointed
 * @param {readonly TimelineTurn[]} turns
 * @param {string} slug
 * @param {string} id
 */
export function pointedHref(pointed, turns, slug, id) {
  const events = (/** @type {string} */ query) => link.events(slug, id, query);
  switch (pointed.kind) {
    case "call":
    case "net":
      return events(followQuery(pointed.of.link));
    case "mark": {
      const turn = turnAt(turns, pointed.of.t);
      const what =
        pointed.of.kind === "compact" || pointed.of.kind === "api" ? `what:${pointed.of.kind}` : "";
      return events([turn ? turnQuery(turn.n) : "", what].filter(Boolean).join(" "));
    }
    default:
      return null;
  }
}

/**
 * What the tooltip says of something pointed: its title and its lines.
 * live: whether its session runs, and a call with no result with it
 * @param {Pointed} pointed
 * @param {number} first
 * @param {number} last
 * @param {boolean} live
 * @returns {{ title: string, rows: [string, string][], tone?: "critical" }}
 */
export function pointedSaid(pointed, first, last, live) {
  const at = (/** @type {number} */ t) => fmt.timeAmong(t, first, last);
  switch (pointed.kind) {
    case "call": {
      const call = pointed.of;
      return {
        title: `${call.tool}${call.lane ? ` of ${call.lane}` : ""}${call.failed ? ", failed" : ""}`,
        rows: [
          ["started", at(call.t)],
          [
            call.running ? (live ? "running for" : "no result after") : "took",
            fmt.gap(call.seconds),
          ],
          ...(call.line ? [/** @type {[string, string]} */ (["", call.line])] : []),
        ],
        ...(call.failed ? { tone: /** @type {const} */ ("critical") } : {}),
      };
    }
    case "net":
      return {
        title: pointed.of.host || "connection",
        rows: [[pointed.of.failed ? "refused" : "opened", at(pointed.of.t)]],
        ...(pointed.of.failed ? { tone: /** @type {const} */ ("critical") } : {}),
      };
    case "turn":
      return {
        title: `turn ${pointed.of.n}`,
        rows: [
          ["started", at(pointed.of.start)],
          ["worked", fmt.gap(pointed.of.took)],
          ["", pointed.of.prompt],
          ["", "a click zooms in on it"],
        ],
      };
    case "mark":
      return { title: MARK_SAID[pointed.of.kind], rows: [["at", at(pointed.of.t)]] };
    case "step":
      return {
        title: "step of the model",
        rows: [
          ["at", at(pointed.of.t)],
          ...(pointed.of.model
            ? [/** @type {[string, string]} */ (["model", pointed.of.model])]
            : []),
        ],
      };
    case "model":
      return {
        title: pointed.of.model,
        rows: [
          ["from", at(pointed.of.start)],
          ["to", at(pointed.of.end)],
          ["steps", fmt.count(pointed.of.steps)],
        ],
      };
    case "health":
      return {
        title: at(pointed.of.t),
        rows: [
          ["memory", fmt.memory(pointed.of.memory)],
          ["cpu", fmt.percent(pointed.of.cpu)],
        ],
      };
    default:
      return { title: "", rows: [] };
  }
}

/**
 * The values of a measure of the samples from one time to another, at
 * each edge as it was between the samples on either side of it, so the
 * line runs edge to edge
 * @param {readonly HealthPoint[]} points
 * @param {(point: HealthPoint) => number | null | undefined} value
 * @param {number} from
 * @param {number} to
 * @returns {[number, number][]}
 */
export function healthWithin(points, value, from, to) {
  /** @type {[number, number][]} */
  const valued = [];
  for (const point of points) {
    const v = value(point);
    if (fmt.isNumber(v)) valued.push([point.t, v]);
  }
  /** @param {number} at */
  const between = (at) => {
    const v = across(valued, at);
    return v === null ? [] : [/** @type {[number, number]} */ ([at, v])];
  };
  const inside = valued.filter(([t]) => t >= from && t <= to);
  return [
    ...(inside[0]?.[0] === from ? [] : between(from)),
    ...inside,
    ...(inside.at(-1)?.[0] === to ? [] : between(to)),
  ];
}

/**
 * What the timeline draws within an axis, lane by lane, each thing with
 * where it is and what keys it: what a pointer finds, in the order of
 * time
 * @param {TimelineAnswer} answer
 * @param {readonly Lane[]} lanes
 * @param {(call: TimelineCall) => string} laneOf
 * @param {readonly HealthPoint[]} health
 * @param {Axis} axis
 */
function drawnOf(answer, lanes, laneOf, health, axis) {
  const index = new Map(lanes.map((lane, place) => [lane.key, place]));
  /** @param {number} t */
  const inside = (t) => t >= axis.from && t <= axis.to;
  /** @param {number} from @param {number} to */
  const crosses = (from, to) => to >= axis.from && from <= axis.to;
  /**
   * Where a span is drawn, as wide as POINTER.leastBar at least
   * @param {number} from
   * @param {number} seconds
   */
  const span = (from, seconds) => {
    const x0 = axis.x(from);
    return { x0, x1: Math.max(x0 + POINTER.leastBar, axis.x(from + seconds)), t: from };
  };
  /**
   * Where a moment is drawn, as far either side of it as its kind reaches
   * @param {keyof typeof REACH} kind
   * @param {number} t
   */
  const moment = (kind, t) => {
    const x = axis.x(t);
    return { x0: x - REACH[kind], x1: x + REACH[kind], t };
  };
  /** @type {Pointed[]} */
  const drawn = [];
  const turns = index.get("turns");
  if (turns !== undefined) {
    for (const turn of answer.turns) {
      if (!crosses(turn.start, turn.start + turn.took)) continue;
      const at = span(turn.start, turn.took);
      drawn.push({ key: `turn-${turn.n}`, lane: turns, ...at, kind: "turn", of: turn });
    }
    for (const mark of answer.marks) {
      if (mark.kind === "prompt" || !inside(mark.t)) continue;
      const at = moment("mark", mark.t);
      drawn.push({ key: `mark-${mark.i}`, lane: turns, ...at, kind: "mark", of: mark });
    }
  }
  const model = index.get("model");
  if (model !== undefined) {
    // Each model from its first step to the first of the next, the last
    // to its own last step
    const runs = (answer.models ?? []).filter((run) => !run.lane);
    runs.forEach((run, place) => {
      const until = runs[place + 1]?.start ?? run.end;
      if (!crosses(run.start, until)) return;
      const at = span(run.start, until - run.start);
      const of = { ...run, after: place > 0 };
      drawn.push({ key: `model-${place}`, lane: model, ...at, kind: "model", of });
    });
    answer.steps.forEach((step, place) => {
      if (step.lane || !inside(step.t)) return;
      const at = moment("step", step.t);
      drawn.push({ key: `step-${place}`, lane: model, ...at, kind: "step", of: step });
    });
  }
  for (const call of answer.calls) {
    const lane = index.get(laneOf(call));
    if (lane === undefined || !crosses(call.t, call.t + call.seconds)) continue;
    const at = span(call.t, call.seconds);
    drawn.push({ key: `call-${call.i}`, lane, ...at, kind: "call", of: call });
  }
  const net = index.get("net");
  if (net !== undefined) {
    for (const one of answer.net) {
      if (!inside(one.t)) continue;
      drawn.push({ key: `net-${one.i}`, lane: net, ...moment("net", one.t), kind: "net", of: one });
    }
  }
  for (const key of ["memory", "cpu"]) {
    const lane = index.get(key);
    if (lane === undefined) continue;
    health.forEach((point, place) => {
      if (!inside(point.t)) return;
      const at = moment("health", point.t);
      drawn.push({ key: `${key}-${place}`, lane, ...at, kind: "health", of: point });
    });
  }
  drawn.sort((a, b) => a.t - b.t);
  return drawn;
}

/**
 * The name of a model over its band, where the band is wide enough: on a
 * ground of its own, over the steps it took
 * @param {Pointed & { kind: "model" }} one
 * @param {readonly number[]} tops
 */
function modelName(one, tops) {
  const name = modelNameOf(one.of.model);
  const width = name.length * LABEL.letter + 8;
  if (one.x1 - one.x0 < width + 4) return null;
  const top = tops[one.lane] ?? 0;
  return h(
    "g",
    { key: `${one.key}-name`, class: "timeline__model-chip" },
    h("rect", { x: one.x0 + 2, y: top + 3, width, height: SIZE.lane - 6 }),
    h("text", { x: one.x0 + 6, y: top + SIZE.lane / 2, "dominant-baseline": "middle" }, name),
  );
}

/**
 * A model as a band of the timeline names it, short: without the name of
 * the family every one of them has
 * @param {string} model
 */
export const modelNameOf = (model) => model.replace(/^claude-/, "");

/**
 * What a pointer at a place of a lane points: of what is drawn there or
 * within POINTER.near of it, the nearest, the narrowest of those it is
 * over
 * @param {readonly Pointed[]} drawn
 * @param {number} lane
 * @param {number} x
 */
export function pointedAt(drawn, lane, x) {
  /** @type {Pointed | null} */
  let best = null;
  let bestOff = Infinity;
  for (const one of drawn) {
    if (one.lane !== lane || one.x0 - POINTER.near > x || one.x1 + POINTER.near < x) continue;
    const off = x < one.x0 ? one.x0 - x : x > one.x1 ? x - one.x1 : 0;
    const wider = best !== null && off === bestOff && one.x1 - one.x0 >= best.x1 - best.x0;
    if (off < bestOff || (off === bestOff && !wider)) {
      best = one;
      bestOff = off;
    }
  }
  return best;
}

/**
 * What the timeline holds, said in a line for those who do not see it
 * @param {TimelineAnswer} answer
 * @param {number} first
 * @param {number} last
 */
export function timelineSaid(answer, first, last) {
  const failed = answer.calls.filter((call) => call.failed).length;
  const refused = answer.net.filter((one) => one.failed).length;
  return [
    `from ${fmt.timeAmong(first, first, last)} to ${fmt.timeAmong(last, first, last)}`,
    fmt.plural(answer.counted.calls, "call"),
    failed ? `${fmt.count(failed)} failed` : "",
    answer.counted.net ? fmt.plural(answer.counted.net, "connection") : "",
    refused ? `${fmt.count(refused)} refused` : "",
  ]
    .filter(Boolean)
    .join(", ");
}

/**
 * What a long conversation's timeline leaves out, said in a line: of
 * each kind it draws the first of, how many of how many. Empty where it
 * draws all.
 * @param {TimelineAnswer} answer
 */
export function cutSaid(answer) {
  const cut = Object.entries(DRAWN_FIRST).flatMap(([kind, one]) => {
    const all = answer.counted[/** @type {keyof typeof DRAWN_FIRST} */ (kind)];
    const drawn = answer[/** @type {keyof typeof DRAWN_FIRST} */ (kind)].length;
    return all > drawn ? [`${fmt.count(drawn)} of ${fmt.plural(all, one)}`] : [];
  });
  return cut.length ? `the first ${cut.join(" and the first ")} are drawn` : "";
}

/**
 * What the link to the events of the turns a zoom shows says: their
 * numbers as the filter it leads to has them, see turnRanges
 * @param {readonly number[]} turns
 */
export const turnsSaid = (turns) =>
  `events of ${turns.length > 1 ? "turns" : "turn"} ${turnRanges(turns).join(", ")}`;

/**
 * The head of a timeline: its title, what it holds, its legend, and,
 * zoomed in, a link to the events of the turns it shows and a button
 * that zooms out
 * @param {{ answer: TimelineAnswer, summary: string, folded: boolean, zoom: readonly [number, number] | null, live: boolean, slug: string, id: string, onZoomOut: () => void }} props
 */
function TimelineHead({ answer, summary, folded, zoom, live, slug, id, onZoomOut }) {
  const failed = answer.calls.some((call) => call.failed) || answer.net.some((one) => one.failed);
  const running = answer.calls.some((call) => call.running);
  const zoomed = zoom ? turnsIn(answer.turns, zoom) : [];
  const query = zoomed.length ? turnQuery(...zoomed) : "";
  /** @param {string} which @param {string} label */
  const item = (which, label) => h(LegendItem, { which, label, family: "timeline__swatch" });
  return h(
    "div",
    { class: "chart__head timeline__head" },
    h("span", { class: "chart__title" }, "timeline"),
    h("span", { class: "text-quiet" }, summary),
    h(
      "span",
      { class: "chart__legend", "aria-hidden": "true" },
      item("turn", "turn"),
      item("step", "step"),
      item("call", "call"),
      failed ? item("failed", "failed") : null,
      running ? item("running", live ? "running" : "no result") : null,
      answer.net.length ? item("net", "connection") : null,
      folded ? item("fold", "pause folded") : null,
    ),
    query
      ? h(
          "a",
          {
            class: "link timeline__events",
            href: link.events(slug, id, query),
            title: `What happened in them, in the events: ${query}`,
          },
          turnsSaid(zoomed),
        )
      : null,
    zoom
      ? h(
          "button",
          {
            type: "button",
            class: "btn btn--sm",
            onClick: onZoomOut,
            title: "Show all of it again (Escape)",
          },
          "zoom out",
        )
      : null,
  );
}

/**
 * The lanes' bands across the drawing, each with its name on the left,
 * cut to as many letters as fit
 * @param {{ lanes: readonly Lane[], tops: readonly number[], width: number, letters: number }} props
 */
const LaneBands = ({ lanes, tops, width, letters }) =>
  lanes.map((lane, place) =>
    h(
      "g",
      { key: lane.key },
      h("rect", {
        class: cx("timeline__band", place % 2 === 1 && "timeline__band--odd"),
        x: 0,
        y: tops[place],
        width,
        height: laneHeight(lane),
      }),
      h(
        "text",
        {
          class: "timeline__name",
          x: SIZE.nameX,
          y: (tops[place] ?? 0) + laneHeight(lane) / 2,
          "dominant-baseline": "middle",
        },
        h("title", null, lane.title),
        lane.name.length > letters ? `${lane.name.slice(0, letters - 1)}…` : lane.name,
      ),
    ),
  );

/**
 * The axis under the lanes and what runs across them: the pauses folded
 * and their lengths, the times named and their grid lines, and the marks
 * @param {{ axis: Axis, labels: ReturnType<typeof axisLabels>, marks: readonly TimelineMark[], height: number }} props
 */
const AxisMarks = ({ axis, labels, marks, height }) => [
  axis.folds.map((fold) =>
    h("rect", {
      key: `fold-${fold.x}`,
      class: "timeline__fold",
      x: fold.x,
      y: 0,
      width: fold.width,
      height,
    }),
  ),
  labels.folds.map(({ fold, said }) =>
    h(
      "text",
      {
        key: `fold-said-${fold.x}`,
        class: "timeline__fold-label",
        x: fold.x + fold.width / 2,
        y: height + SIZE.axis - SIZE.labelRise,
        "text-anchor": "middle",
      },
      said,
    ),
  ),
  labels.ticks.map(({ t, said }) =>
    h(
      "g",
      { key: `tick-${t}` },
      h("line", { class: "chart__grid", x1: axis.x(t), x2: axis.x(t), y1: 0, y2: height }),
      h(
        "text",
        {
          class: "chart__tick",
          x: axis.x(t),
          y: height + SIZE.axis - SIZE.labelRise,
          "text-anchor": "middle",
        },
        said,
      ),
    ),
  ),
  marks
    .filter((mark) => mark.t >= axis.from && mark.t <= axis.to)
    .map((mark) =>
      h("line", {
        key: `mark-${mark.i}`,
        class: cx("timeline__mark", `timeline__mark--${mark.kind}`),
        x1: axis.x(mark.t),
        x2: axis.x(mark.t),
        y1: 0,
        y2: height,
      }),
    ),
];

/**
 * The highest of a measure of the samples, 0 for none
 * @param {readonly HealthPoint[]} points
 * @param {(point: HealthPoint) => number | null | undefined} value
 */
function peakOf(points, value) {
  let peak = 0;
  for (const point of points) peak = Math.max(peak, value(point) ?? 0);
  return peak;
}

/** @param {HealthPoint} point */
const memoryOf = (point) => point.memory;
/** @param {HealthPoint} point */
const cpuOf = (point) => point.cpu;

/**
 * The sandbox's memory and CPU, each an area on its lane up to its peak,
 * for what ran to be seen beside what it used: the tooltip says how much
 * that was
 * @param {{ lanes: readonly Lane[], tops: readonly number[], health: readonly HealthPoint[], axis: Axis }} props
 */
function HealthAreas({ lanes, tops, health, axis }) {
  const paths = useMemo(
    () =>
      lanes.flatMap((lane, place) => {
        if (!isHealth(lane)) return [];
        const value = lane.kind === "memory" ? memoryOf : cpuOf;
        const top = PEAK_ROOM * peakOf(health, value);
        if (!(top > 0)) return [];
        const foot = (tops[place] ?? 0) + SIZE.healthLane - 2;
        const tall = SIZE.healthLane - 6;
        const y = (/** @type {number} */ v) => foot - Math.min(1, v / top) * tall;
        const shown = healthWithin(health, value, axis.from, axis.to);
        return [{ kind: lane.kind, d: areaPath(shown, axis.x, y, foot) }];
      }),
    [lanes, tops, health, axis],
  );
  return paths.map(({ kind, d }) =>
    h("path", { key: `area-${kind}`, class: cx("timeline__area", `timeline__area--${kind}`), d }),
  );
}

/**
 * The timeline of a conversation, see the module. written: when its
 * transcript was last written, see activity. live: whether its session
 * runs. tail: whether its trace is read again as the session writes it:
 * it then runs on to now (see runOn), but while zoomed in, its lanes as
 * its answer has them.
 * @param {{ answer: TimelineAnswer, agents: readonly TraceAgent[], health: readonly HealthPoint[], written: number | null, live: boolean, tail: boolean, slug: string, id: string }} props
 */
export function Timeline({ answer: made, agents, health, written, live, tail, slug, id }) {
  const body = useRef(/** @type {HTMLDivElement | null} */ (null));
  const svg = useRef(/** @type {SVGSVGElement | null} */ (null));
  const width = useWidth(body) || FIRST_WIDTH;
  const [zoom, setZoom] = useState(/** @type {[number, number] | null} */ (null));
  // What the tooltip says, by its key: pointed at, or stepped to by keys
  const [chosen, setChosen] = useState(/** @type {string | null} */ (null));
  const [drag, setDrag] = useState(/** @type {{ x0: number, x1: number } | null} */ (null));
  // How many seconds a pixel is, as the axis last drawn had it
  const perPixel = useRef(1);
  const until = useUntil(tail && !zoom, perPixel);
  const runsOn = until !== null;
  const answer = useMemo(() => (until === null ? made : runOn(made, until)), [made, until]);

  const spans = useMemo(() => activity(answer, written, runsOn), [answer, written, runsOn]);
  const healthy = health.length > 1;
  const { lanes, laneOf } = useMemo(() => lanesOf(made, agents, healthy), [made, agents, healthy]);
  const { tops, height: lanesHeight } = useMemo(() => laneTops(lanes), [lanes]);
  const names = width < SIZE.narrow ? SIZE.namesNarrow : SIZE.names;
  const letters = Math.floor((names - SIZE.nameX - SIZE.nameEnd) / SIZE.letter);
  const plotWidth = Math.max(SIZE.leastPlot, width - names - SIZE.right);
  const axis = useMemo(
    () => foldedAxis(spans, zoom, names, plotWidth),
    [spans, zoom, names, plotWidth],
  );
  perPixel.current = axis.scale > 0 ? 1 / axis.scale : 1;
  const drawn = useMemo(
    () => drawnOf(answer, lanes, laneOf, health, axis),
    [answer, lanes, laneOf, health, axis],
  );
  const byKey = useMemo(() => new Map(drawn.map((one) => [one.key, one])), [drawn]);
  // What the keys go through: what a click leads somewhere from, in time
  // order
  const steppable = useMemo(
    () =>
      drawn.filter((one) => one.kind !== "step" && one.kind !== "health" && one.kind !== "model"),
    [drawn],
  );
  // What is drawn the same as the pointer moves, made again only when
  // what it draws changes
  const shapes = useMemo(
    () =>
      h(
        "g",
        null,
        drawn.map((one) => drawnShape(one, tops)),
        drawn.map((one) => (one.kind === "model" ? modelName(one, tops) : null)),
      ),
    [drawn, tops],
  );
  const height = lanesHeight + SIZE.axis;
  const first = answer.start ?? axis.from;
  const last = answer.end ?? axis.to;
  const labels = useMemo(
    () => axisLabels(axis, (t) => fmt.timeAmong(t, first, last), names + plotWidth + SIZE.right),
    [axis, first, last, names, plotWidth],
  );
  const shown = chosen === null ? null : (byKey.get(chosen) ?? null);
  const summary = timelineSaid(answer, first, last);

  /**
   * What is drawn at a place of the drawing, none off the lanes
   * @param {{ x: number, y: number }} place
   */
  const pointedOf = ({ x, y }) =>
    y < lanesHeight
      ? pointedAt(
          drawn,
          tops.findLastIndex((top) => y >= top),
          x,
        )
      : null;

  /**
   * Do what a click on something drawn does: zoom in on a turn, or show
   * its events. Whether it did either.
   * @param {Pointed} one
   */
  const activate = (one) => {
    if (one.kind === "turn") {
      setZoom(turnZoom(one.of));
      setChosen(null);
      return true;
    }
    const href = pointedHref(one, answer.turns, slug, id);
    if (href) go(href);
    return Boolean(href);
  };

  /** @param {PointerEvent} event */
  const onPointerDown = (event) => {
    if (event.button !== 0) return;
    const { x } = placeIn(svg.current, event, width);
    /** @type {Element} */ (event.currentTarget).setPointerCapture(event.pointerId);
    setDrag({ x0: x, x1: x });
  };
  /** @param {PointerEvent} event */
  const onPointerMove = (event) => {
    const place = placeIn(svg.current, event, width);
    if (drag) {
      setDrag({ ...drag, x1: Math.max(names, Math.min(names + plotWidth, place.x)) });
      return;
    }
    setChosen(pointedOf(place)?.key ?? null);
  };
  // A click is read where it ends, a touch having pointed nothing before
  /** @param {PointerEvent} event */
  const onPointerUp = (event) => {
    if (!drag) return;
    const place = placeIn(svg.current, event, width);
    setDrag(null);
    if (Math.abs(place.x - drag.x0) >= POINTER.leastDrag) {
      const from = axis.t(Math.min(place.x, drag.x0));
      const to = axis.t(Math.max(place.x, drag.x0));
      if (to > from) {
        setZoom([from, to]);
        setChosen(null);
      }
      return;
    }
    const one = pointedOf(place);
    if (one) activate(one);
  };

  /** @param {KeyboardEvent} event */
  const onKeyDown = (event) => {
    if (event.key === "Escape") {
      if (chosen !== null) setChosen(null);
      else if (zoom) setZoom(null);
      else return;
      event.preventDefault();
      return;
    }
    if (event.key === "Enter") {
      if (shown && activate(shown)) event.preventDefault();
      return;
    }
    const step = keyStep(event.key);
    if (step === null || !steppable.length) return;
    event.preventDefault();
    const at = steppable.findIndex((one) => one.key === chosen);
    setChosen(steppable[stepped(steppable.length, at, step)]?.key ?? null);
  };

  const tip = shown ? pointedSaid(shown, first, last, live) : null;
  const lane = shown ? lanes[shown.lane] : undefined;
  const cut = cutSaid(answer);

  return h(
    "section",
    { class: "timeline", "aria-label": "timeline" },
    h(TimelineHead, {
      answer,
      summary,
      folded: axis.folds.length > 0,
      zoom,
      live,
      slug,
      id,
      onZoomOut: () => setZoom(null),
    }),
    h(
      "div",
      {
        class: "timeline__body",
        ref: body,
        tabIndex: 0,
        role: "group",
        "aria-label": `timeline, ${summary}. Drag across it to zoom in. The arrow keys go from one turn, mark, call or connection to the next, Enter zooms in on a turn or opens the others in the events`,
        onKeyDown,
        onBlur: () => setChosen(null),
      },
      h(
        "svg",
        {
          ref: svg,
          class: cx("timeline__svg", drag && "timeline__svg--dragging"),
          viewBox: `0 0 ${width} ${height}`,
          width,
          height,
          "aria-hidden": "true",
        },
        h(LaneBands, { lanes, tops, width, letters }),
        h(AxisMarks, { axis, labels, marks: answer.marks, height: lanesHeight }),
        runsOn && answer.end !== null && answer.end <= axis.to
          ? h("line", {
              class: "timeline__now",
              x1: axis.x(answer.end),
              x2: axis.x(answer.end),
              y1: 0,
              y2: lanesHeight,
            })
          : null,
        shapes,
        h(HealthAreas, { lanes, tops, health, axis }),
        shown && lane
          ? h("rect", {
              class: "timeline__pointed",
              x: shown.x0 - 2,
              y: (tops[shown.lane] ?? 0) + 1,
              width: shown.x1 - shown.x0 + 4,
              height: laneHeight(lane) - 2,
            })
          : null,
        drag
          ? h("rect", {
              class: "timeline__drag",
              x: Math.min(drag.x0, drag.x1),
              y: 0,
              width: Math.abs(drag.x1 - drag.x0),
              height: lanesHeight,
            })
          : null,
        h("rect", {
          class: cx(
            "chart__hit",
            shown &&
              (shown.kind === "turn" || pointedHref(shown, answer.turns, slug, id)) &&
              "timeline__hit--link",
          ),
          x: names,
          y: 0,
          width: plotWidth,
          height,
          onPointerDown,
          onPointerMove,
          onPointerUp,
          onPointerCancel: () => setDrag(null),
          onPointerLeave: () => drag || setChosen(null),
          onDblClick: () => setZoom(null),
        }),
      ),
      h(
        Tooltip,
        {
          x: shown ? (shown.x0 + shown.x1) / 2 : null,
          width,
          top: shown && lane ? (tops[shown.lane] ?? 0) + laneHeight(lane) + 2 : undefined,
          className: "timeline__tip",
        },
        tip
          ? [
              h("div", { class: cx("tooltip__title", tip.tone && "text-critical") }, tip.title),
              tip.rows.map(([name, value], place) =>
                h(
                  "div",
                  {
                    key: place,
                    class: cx("timeline__tip-row", !name && "timeline__tip-row--line"),
                  },
                  name ? h("span", { class: "tooltip__name" }, name) : null,
                  h("span", { class: "tooltip__value" }, value),
                ),
              ),
            ]
          : null,
      ),
    ),
    cut ? h("p", { class: "unlisted" }, cut) : null,
  );
}

/**
 * The shape of something drawn on its lane, about the middle of where it
 * is for a moment
 * @param {Pointed} one
 * @param {readonly number[]} tops
 */
function drawnShape(one, tops) {
  const top = tops[one.lane] ?? 0;
  const middle = top + SIZE.lane / 2;
  const centre = (one.x0 + one.x1) / 2;
  switch (one.kind) {
    case "turn":
      return h(
        "g",
        { key: one.key },
        h("rect", {
          class: "timeline__turn",
          x: one.x0,
          y: top + 3,
          width: one.x1 - one.x0,
          height: SIZE.lane - 6,
        }),
        one.x1 - one.x0 > TURN_NAMED
          ? h(
              "text",
              {
                class: "timeline__turn-name",
                x: one.x0 + 4,
                y: middle,
                "dominant-baseline": "middle",
              },
              String(one.of.n),
            )
          : null,
      );
    case "mark":
      return h("path", {
        key: one.key,
        class: `timeline__glyph--${one.of.kind}`,
        d: `M${centre.toFixed(1)},${top + 2}l4,7l-4,7l-4,-7z`,
      });
    case "model":
      return h(
        "g",
        { key: one.key },
        h("rect", {
          class: "timeline__model",
          x: one.x0,
          y: top + 2,
          width: one.x1 - one.x0,
          height: SIZE.lane - 4,
        }),
        one.of.after
          ? h("line", {
              class: "timeline__model-edge",
              x1: one.x0,
              x2: one.x0,
              y1: top + 2,
              y2: top + SIZE.lane - 2,
            })
          : null,
      );
    case "step":
      return h("line", {
        key: one.key,
        class: "timeline__step",
        x1: centre,
        x2: centre,
        y1: top + 4,
        y2: top + SIZE.lane - 4,
      });
    case "call":
      return h("rect", {
        key: one.key,
        class: cx(
          "timeline__call",
          one.of.lane && "timeline__call--agent",
          one.of.failed && "timeline__call--failed",
          one.of.running && "timeline__call--running",
        ),
        x: one.x0,
        y: middle - SIZE.bar / 2,
        width: one.x1 - one.x0,
        height: SIZE.bar,
      });
    case "net":
      return h("rect", {
        key: one.key,
        class: cx("timeline__net", one.of.failed && "timeline__net--failed"),
        x: centre - SIZE.tick / 2,
        y: middle - SIZE.bar / 2,
        width: SIZE.tick,
        height: SIZE.bar,
      });
    default:
      return null;
  }
}
