// The timeline of a conversation, as GET .../timeline says it (see
// timeline.py): time runs across, each turn a band from its prompt to
// what Claude did last in it, the model's steps ticks under it, and each
// call a bar from when it started for as long as it ran, Claude's own on
// a lane of its tool and a subagent's on a lane of its own. Under them,
// the connections opened and the sandbox's memory and CPU, for what ran
// to be seen beside what it used. What failed is red, what still runs is
// hatched. A pause longer than FOLD_AFTER, as between turns, is folded to
// a narrow gap that says how long it was.
//
// Dragging across it, or a click on a turn, zooms in on that time, with
// a link to the events of the turns it shows. A pointer over a bar says
// what it is and a click leads to its event. With the focus on it, the
// arrow keys go from one call or connection to the next and Enter opens
// it, Escape lets go of it, then zooms out.

import { h } from "preact";
import { useLayoutEffect, useMemo, useRef, useState } from "preact/hooks";
import { cx } from "../dom.js";
import * as fmt from "../format.js";
import { go, link } from "../router.js";
import { followQuery, turnQuery } from "./events.js";

/** @import { HealthPoint, TimelineAnswer, TimelineCall, TimelineConnection, TimelineMark, TimelineTurn, TraceAgent } from "../types" */

// A pause longer than this, in seconds, is folded, to so many pixels
const FOLD_AFTER = 60;
const FOLD_WIDTH = 32;
// The least a run of what happened is drawn as, in seconds, so a lone
// moment between pauses has some width
const LEAST_RUN = 6;
// The sizes of the drawing, in pixels: the names of the lanes on the
// left, a lane and a bar on it, a lane of the sandbox's health, the axis
const NAMES = 132;
// Narrower than this, the names have less room, as many letters as fit
const NARROW = 600;
const NAMES_NARROW = 96;
const LETTER = 6.5;
const RIGHT = 8;
const LANE = 18;
const BAR = 10;
const HEALTH_LANE = 30;
const AXIS = 20;
// The least a bar is drawn as, how far off it a pointer still points it,
// and how far a drag goes before it zooms rather than clicks
const LEAST_BAR = 2;
const NEAR = 4;
const LEAST_DRAG = 6;
// The room on either side of a turn zoomed in on, of its time
const TURN_ROOM = 0.02;
// The least width of a turn that its number is written in
const TURN_NAMED = 24;
// The least room between two times on the axis, the width of a letter
// of its labels and the least gap between two of them
const LABEL_ROOM = 96;
const LABEL_LETTER = 6.8;
const LABEL_GAP = 12;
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
const MARK_SAID = {
  prompt: "prompt",
  compact: "compaction",
  api: "error of the API",
  stopped: "stopped by the user",
};

/**
 * A lane: what keys it, what it is named and what it draws
 * @typedef {{ key: string, name: string, title: string, kind: "turns" | "model" | "tool" | "agent" | "net" | "memory" | "cpu" }} Lane
 */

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
 * Something drawn that a pointer can point: what it is and where
 * @typedef {{ lane: number, x0: number, x1: number, t: number, kind: "call", of: TimelineCall }
 *   | { lane: number, x0: number, x1: number, t: number, kind: "net", of: TimelineConnection }
 *   | { lane: number, x0: number, x1: number, t: number, kind: "turn", of: TimelineTurn }
 *   | { lane: number, x0: number, x1: number, t: number, kind: "mark", of: TimelineMark }
 *   | { lane: number, x0: number, x1: number, t: number, kind: "step", of: { t: number } }
 *   | { lane: number, x0: number, x1: number, t: number, kind: "health", of: HealthPoint }} Pointed
 */

/**
 * The spans of time something happened in, in order and joined where
 * they meet: the turns, the calls, and the steps, connections and marks,
 * each a moment
 * @param {TimelineAnswer} answer
 * @returns {[number, number][]}
 */
export function activity(answer) {
  /** @type {[number, number][]} */
  const spans = [
    ...answer.turns.map(
      (turn) => /** @type {[number, number]} */ ([turn.start, turn.start + turn.took]),
    ),
    ...answer.calls.map(
      (call) => /** @type {[number, number]} */ ([call.t, call.t + call.seconds]),
    ),
    ...[...answer.steps, ...answer.net, ...answer.marks].map(
      (one) => /** @type {[number, number]} */ ([one.t, one.t]),
    ),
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
 * The axis of time across so many pixels, from left: the runs of what
 * happened within the zoom, each as wide as it was long, the pauses
 * longer than FOLD_AFTER between them folded. x gives where a time is
 * drawn, a time in a fold across it, and t the time drawn at a place.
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
    if (last && from - last.to <= FOLD_AFTER) last.to = Math.max(last.to, to);
    else runs.push({ from, to });
  }
  if (!runs.length) runs.push({ from: lo, to: hi });
  for (const run of runs) {
    const short = LEAST_RUN - (run.to - run.from);
    if (short > 0 && !zoom) ((run.from -= short / 2), (run.to += short / 2));
  }
  const folds = runs.length - 1;
  const foldWidth = folds ? Math.min(FOLD_WIDTH, (width * 0.3) / folds) : 0;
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
  /** @param {number} t */
  const x = (t) => {
    const first = drawn[0];
    const last = drawn.at(-1);
    if (!first || !last) return left;
    if (t <= first.from) return first.x0;
    if (t >= last.to) return last.x1;
    for (let place = 0; place < drawn.length; place += 1) {
      const run = /** @type {Run} */ (drawn[place]);
      if (t <= run.to) {
        if (t >= run.from) return run.x0 + (t - run.from) * scale;
        const before = /** @type {Run} */ (drawn[place - 1]);
        const share = (t - before.to) / (run.from - before.to || 1);
        return before.x1 + share * (run.x0 - before.x1);
      }
    }
    return last.x1;
  };
  /** @param {number} place */
  const t = (place) => {
    const first = drawn[0];
    const last = drawn.at(-1);
    if (!first || !last) return lo;
    if (place <= first.x0) return first.from;
    if (place >= last.x1) return last.to;
    for (let index = 0; index < drawn.length; index += 1) {
      const run = /** @type {Run} */ (drawn[index]);
      if (place <= run.x1) {
        if (place >= run.x0) return run.from + (place - run.x0) / (scale || 1);
        const before = /** @type {Run} */ (drawn[index - 1]);
        const share = (place - before.x1) / (run.x0 - before.x1 || 1);
        return before.to + share * (run.from - before.to);
      }
    }
    return last.to;
  };
  return { x, t, runs: drawn, folds: gaps, from: drawn[0]?.from ?? lo, to: drawn.at(-1)?.to ?? hi };
}

/** @typedef {ReturnType<typeof foldedAxis>} Axis */

/**
 * The times the axis names, at round steps within the runs drawn, as far
 * apart as LABEL_ROOM at least
 * @param {Axis} axis
 */
export function timeTicks(axis) {
  const seconds = axis.runs.reduce((sum, run) => sum + (run.to - run.from), 0);
  const pixels = axis.runs.reduce((sum, run) => sum + (run.x1 - run.x0), 0);
  const least = pixels > 0 ? (seconds * LABEL_ROOM) / pixels : seconds;
  const step = STEPS.find((one) => one >= least) ?? Math.ceil(least / 86400) * 86400;
  /** @type {number[]} */
  const ticks = [];
  let last = -Infinity;
  for (const run of axis.runs) {
    for (let at = Math.ceil(run.from / step) * step; at <= run.to; at += step) {
      if (axis.x(at) - last >= LABEL_ROOM) {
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
    const half = (said.length * LABEL_LETTER) / 2;
    const from = x - half;
    const to = x + half;
    if (from < 0 || to > end) return false;
    if (taken.some(([left, right]) => from < right + LABEL_GAP && to + LABEL_GAP > left))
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
  /** @type {string[]} */
  const subagents = [];
  for (const call of answer.calls) {
    if (call.lane) {
      if (!subagents.includes(call.lane)) subagents.push(call.lane);
    } else took.set(call.tool, (took.get(call.tool) ?? 0) + Math.max(call.seconds, 0.001));
  }
  const ranked = [...took.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  const own = ranked.slice(0, ranked.length > TOOL_LANES ? TOOL_LANES - 1 : TOOL_LANES);
  const others = ranked.length - own.length;
  const number = (/** @type {string} */ link) => Number(link.slice(1)) || 0;
  subagents.sort((a, b) => number(a) - number(b));
  /** @type {Lane[]} */
  const lanes = [
    ...(answer.turns.length || answer.marks.length
      ? [
          /** @type {Lane} */ ({
            key: "turns",
            name: "turns",
            title: "each turn, from its prompt to what Claude did last in it",
            kind: "turns",
          }),
        ]
      : []),
    ...(answer.steps.some((step) => !step.lane)
      ? [
          /** @type {Lane} */ ({
            key: "model",
            name: "model",
            title: "each step of the model's, as its answer came",
            kind: "model",
          }),
        ]
      : []),
    ...own.map(
      ([tool]) =>
        /** @type {Lane} */ ({
          key: `tool:${tool}`,
          name: tool,
          title: `Claude's calls of ${tool}`,
          kind: "tool",
        }),
    ),
    ...(others
      ? [
          /** @type {Lane} */ ({
            key: OTHER_TOOLS,
            name: `${fmt.count(others)} more tools`,
            title: "Claude's calls of the other tools",
            kind: "tool",
          }),
        ]
      : []),
    ...subagents.map(
      (link) =>
        /** @type {Lane} */ ({
          key: `agent:${link}`,
          name: agentName(link, agents),
          title: `the calls of subagent ${link}`,
          kind: "agent",
        }),
    ),
    ...(answer.net.length
      ? [
          /** @type {Lane} */ ({
            key: "net",
            name: "net",
            title: "each connection opened, or refused",
            kind: "net",
          }),
        ]
      : []),
    ...(healthy
      ? [
          /** @type {Lane} */ ({
            key: "memory",
            name: "memory",
            title: "the sandbox's memory, up to its peak",
            kind: "memory",
          }),
          /** @type {Lane} */ ({
            key: "cpu",
            name: "cpu",
            title: "the sandbox's CPU, up to its peak",
            kind: "cpu",
          }),
        ]
      : []),
  ];
  const owned = new Set(own.map(([tool]) => tool));
  /** @param {TimelineCall} call */
  const laneOf = (call) =>
    call.lane ? `agent:${call.lane}` : owned.has(call.tool) ? `tool:${call.tool}` : OTHER_TOOLS;
  return { lanes, laneOf };
}

/**
 * Where each lane is drawn, from the top, and how high
 * @param {readonly Lane[]} lanes
 */
function laneTops(lanes) {
  /** @type {number[]} */
  const tops = [];
  let at = 0;
  for (const lane of lanes) {
    tops.push(at);
    at += lane.kind === "memory" || lane.kind === "cpu" ? HEALTH_LANE : LANE;
  }
  return { tops, height: at };
}

/** @param {Lane} lane */
const laneHeight = (lane) => (lane.kind === "memory" || lane.kind === "cpu" ? HEALTH_LANE : LANE);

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
  const events = (/** @type {string} */ query) => link.conversation(slug, id, query, "events");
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
 * What the tooltip says of something pointed: its title and its lines
 * @param {Pointed} pointed
 * @param {number} first
 * @param {number} last
 * @returns {{ title: string, rows: [string, string][], tone?: "critical" }}
 */
export function pointedSaid(pointed, first, last) {
  const at = (/** @type {number} */ t) => fmt.timeAmong(t, first, last);
  switch (pointed.kind) {
    case "call": {
      const call = pointed.of;
      return {
        title: `${call.tool}${call.lane ? ` of ${call.lane}` : ""}${call.failed ? ", failed" : ""}`,
        rows: [
          ["started", at(call.t)],
          [call.running ? "running for" : "took", fmt.gap(call.seconds)],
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
      return { title: "step of the model", rows: [["at", at(pointed.of.t)]] };
    case "health":
      return {
        title: at(pointed.of.t),
        rows: [
          ["memory", fmt.memory(pointed.of.memory ?? undefined)],
          ["cpu", fmt.percent(pointed.of.cpu ?? undefined)],
        ],
      };
    default:
      return { title: "", rows: [] };
  }
}

/**
 * The path of a measure of the samples within the axis, as an area over
 * the foot of its lane, against the top given
 * @param {readonly HealthPoint[]} points
 * @param {(point: HealthPoint) => number | null | undefined} value
 * @param {number} top
 * @param {Axis} axis
 * @param {number} y0
 * @param {number} height
 */
function areaOf(points, value, top, axis, y0, height) {
  const shown = healthWithin(points, value, axis.from, axis.to);
  const first = shown[0];
  const last = shown.at(-1);
  if (!first || !last || shown.length < 2 || !(top > 0)) return "";
  const foot = y0 + height - 2;
  const tall = height - 6;
  const line = shown
    .map(([t, v], place) => {
      const y = foot - Math.min(1, v / top) * tall;
      return `${place ? "L" : "M"}${axis.x(t).toFixed(1)},${y.toFixed(1)}`;
    })
    .join("");
  return `${line}L${axis.x(last[0]).toFixed(1)},${foot}L${axis.x(first[0]).toFixed(1)},${foot}Z`;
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
    const after = valued.findIndex(([t]) => t >= at);
    const next = valued[after];
    const before = valued[after - 1];
    if (!next || !before) return null;
    const share = (at - before[0]) / (next[0] - before[0] || 1);
    return /** @type {[number, number]} */ ([at, before[1] + share * (next[1] - before[1])]);
  };
  const inside = valued.filter(([t]) => t >= from && t <= to);
  const start = inside[0]?.[0] === from ? null : between(from);
  const end = inside.at(-1)?.[0] === to ? null : between(to);
  return [...(start ? [start] : []), ...inside, ...(end ? [end] : [])];
}

/**
 * What the timeline draws within an axis, lane by lane, each thing with
 * where it is: what a pointer finds, in the order of time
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
  /** @type {Pointed[]} */
  const drawn = [];
  const turns = index.get("turns");
  if (turns !== undefined) {
    for (const turn of answer.turns) {
      if (!crosses(turn.start, turn.start + turn.took)) continue;
      const x0 = axis.x(turn.start);
      drawn.push({
        lane: turns,
        x0,
        x1: Math.max(x0 + LEAST_BAR, axis.x(turn.start + turn.took)),
        t: turn.start,
        kind: "turn",
        of: turn,
      });
    }
    for (const mark of answer.marks) {
      if (mark.kind === "prompt" || !inside(mark.t)) continue;
      const x0 = axis.x(mark.t);
      drawn.push({ lane: turns, x0: x0 - 3, x1: x0 + 3, t: mark.t, kind: "mark", of: mark });
    }
  }
  const model = index.get("model");
  if (model !== undefined) {
    for (const step of answer.steps) {
      if (step.lane || !inside(step.t)) continue;
      const x0 = axis.x(step.t);
      drawn.push({ lane: model, x0: x0 - 1, x1: x0 + 1, t: step.t, kind: "step", of: step });
    }
  }
  for (const call of answer.calls) {
    const lane = index.get(laneOf(call));
    if (lane === undefined || !crosses(call.t, call.t + call.seconds)) continue;
    const x0 = axis.x(call.t);
    const x1 = Math.max(x0 + LEAST_BAR, axis.x(call.t + call.seconds));
    drawn.push({ lane, x0, x1, t: call.t, kind: "call", of: call });
  }
  const net = index.get("net");
  if (net !== undefined) {
    for (const one of answer.net) {
      if (!inside(one.t)) continue;
      const x0 = axis.x(one.t);
      drawn.push({ lane: net, x0: x0 - 2, x1: x0 + 2, t: one.t, kind: "net", of: one });
    }
  }
  for (const key of ["memory", "cpu"]) {
    const lane = index.get(key);
    if (lane === undefined) continue;
    for (const point of health) {
      if (!inside(point.t)) continue;
      const x0 = axis.x(point.t);
      drawn.push({ lane, x0: x0 - 1, x1: x0 + 1, t: point.t, kind: "health", of: point });
    }
  }
  drawn.sort((a, b) => a.t - b.t);
  return drawn;
}

/**
 * What a pointer at a place of a lane points: of what is drawn there or
 * within NEAR of it, the nearest, the narrowest of those it is over
 * @param {readonly Pointed[]} drawn
 * @param {number} lane
 * @param {number} x
 */
export function pointedAt(drawn, lane, x) {
  /** @type {Pointed | null} */
  let best = null;
  let bestOff = Infinity;
  for (const one of drawn) {
    if (one.lane !== lane || one.x0 - NEAR > x || one.x1 + NEAR < x) continue;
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
 * The swatch of a kind of thing drawn, for the legend
 * @param {{ which: string }} props
 */
const Swatch = ({ which }) =>
  h("span", { class: cx("timeline__swatch", `timeline__swatch--${which}`), "aria-hidden": "true" });

/** @param {{ which: string, label: string }} props */
const LegendItem = ({ which, label }) =>
  h("span", { class: "legend-item" }, h(Swatch, { which }), label);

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
 * The timeline of a conversation, see the module
 * @param {{ answer: TimelineAnswer, agents: readonly TraceAgent[], health: readonly HealthPoint[], slug: string, id: string }} props
 */
export function Timeline({ answer, agents, health, slug, id }) {
  const body = useRef(/** @type {HTMLDivElement | null} */ (null));
  const svg = useRef(/** @type {SVGSVGElement | null} */ (null));
  const [width, setWidth] = useState(FIRST_WIDTH);
  const [zoom, setZoom] = useState(/** @type {[number, number] | null} */ (null));
  const [pointed, setPointed] = useState(/** @type {Pointed | null} */ (null));
  const [focused, setFocused] = useState(/** @type {number | null} */ (null));
  const [drag, setDrag] = useState(/** @type {{ x0: number, x1: number } | null} */ (null));

  useLayoutEffect(() => {
    const element = body.current;
    if (!element) return undefined;
    const observer = new ResizeObserver((entries) => {
      const next = Math.floor(entries[0]?.contentRect.width ?? 0);
      if (next > 0) setWidth(next);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const spans = useMemo(() => activity(answer), [answer]);
  const healthy = health.length > 1;
  const { lanes, laneOf } = useMemo(
    () => lanesOf(answer, agents, healthy),
    [answer, agents, healthy],
  );
  const { tops, height: lanesHeight } = laneTops(lanes);
  const names = width < NARROW ? NAMES_NARROW : NAMES;
  const letters = Math.floor((names - 10) / LETTER);
  const plotWidth = Math.max(40, width - names - RIGHT);
  const axis = useMemo(
    () => foldedAxis(spans, zoom, names, plotWidth),
    [spans, zoom, names, plotWidth],
  );
  const drawn = useMemo(
    () => drawnOf(answer, lanes, laneOf, health, axis),
    [answer, lanes, laneOf, health, axis],
  );
  // What the keys go through: the calls and connections, in time order
  const steppable = useMemo(
    () => drawn.filter((one) => one.kind === "call" || one.kind === "net"),
    [drawn],
  );
  const height = lanesHeight + AXIS;
  const first = answer.start ?? axis.from;
  const last = answer.end ?? axis.to;
  const labels = useMemo(
    () => axisLabels(axis, (t) => fmt.timeAmong(t, first, last), names + plotWidth + RIGHT),
    [axis, first, last, names, plotWidth],
  );
  // Each to its peak, for what ran to be seen beside what it used: the
  // tooltip says how much that was
  const memoryTop = PEAK_ROOM * Math.max(0, ...health.map((point) => point.memory ?? 0));
  const cpuTop = PEAK_ROOM * Math.max(0, ...health.map((point) => point.cpu ?? 0));
  const shown = focused !== null ? (steppable[focused] ?? null) : pointed;

  /** @param {PointerEvent} event */
  const placeOf = (event) => {
    const box = svg.current?.getBoundingClientRect();
    if (!box) return { x: 0, y: 0 };
    const scale = width / (box.width || width);
    return { x: (event.clientX - box.left) * scale, y: (event.clientY - box.top) * scale };
  };
  /** @param {number} y */
  const laneAt = (y) => tops.findLastIndex((top) => y >= top);

  /** @param {PointerEvent} event */
  const onPointerDown = (event) => {
    if (event.button !== 0) return;
    const { x } = placeOf(event);
    /** @type {Element} */ (event.currentTarget).setPointerCapture(event.pointerId);
    setDrag({ x0: x, x1: x });
  };
  /** @param {PointerEvent} event */
  const onPointerMove = (event) => {
    const { x, y } = placeOf(event);
    if (drag) {
      setDrag({ ...drag, x1: Math.max(names, Math.min(names + plotWidth, x)) });
      return;
    }
    setFocused(null);
    setPointed(y < lanesHeight ? pointedAt(drawn, laneAt(y), x) : null);
  };
  /** @param {PointerEvent} event */
  const onPointerUp = (event) => {
    if (!drag) return;
    const { x } = placeOf(event);
    setDrag(null);
    if (Math.abs(x - drag.x0) >= LEAST_DRAG) {
      const from = axis.t(Math.min(x, drag.x0));
      const to = axis.t(Math.max(x, drag.x0));
      if (to > from) {
        setZoom([from, to]);
        setPointed(null);
      }
      return;
    }
    if (pointed?.kind === "turn") {
      setZoom(turnZoom(pointed.of));
      setPointed(null);
      return;
    }
    const href = pointed ? pointedHref(pointed, answer.turns, slug, id) : null;
    if (href) go(href);
  };

  /** @param {KeyboardEvent} event */
  const onKeyDown = (event) => {
    if (event.key === "Escape") {
      if (focused !== null || pointed) {
        setFocused(null);
        setPointed(null);
      } else if (zoom) setZoom(null);
      else return;
      event.preventDefault();
      return;
    }
    if (event.key === "Enter" && shown) {
      const href = pointedHref(shown, answer.turns, slug, id);
      if (href) {
        event.preventDefault();
        go(href);
      }
      return;
    }
    const moves = { ArrowLeft: -1, ArrowRight: 1, Home: -Infinity, End: Infinity };
    if (!(event.key in moves) || !steppable.length) return;
    event.preventDefault();
    const step = moves[/** @type {keyof typeof moves} */ (event.key)];
    const next = Number.isFinite(step)
      ? focused === null
        ? step > 0
          ? 0
          : steppable.length - 1
        : focused + step
      : step < 0
        ? 0
        : steppable.length - 1;
    setPointed(null);
    setFocused(Math.max(0, Math.min(steppable.length - 1, next)));
  };

  const said = shown ? pointedSaid(shown, first, last) : null;
  const tipX = shown ? (shown.x0 + shown.x1) / 2 : 0;
  const tipTop = shown
    ? (tops[shown.lane] ?? 0) + laneHeight(/** @type {Lane} */ (lanes[shown.lane]))
    : 0;
  const failed = answer.calls.some((call) => call.failed) || answer.net.some((one) => one.failed);
  const running = answer.calls.some((call) => call.running);
  // The turns zoomed in on, whose events a link shows
  const zoomed = zoom ? turnsIn(answer.turns, zoom) : [];
  const zoomedQuery = zoomed.length ? `turn:${zoomed.join(",")}` : "";
  const cut = answer.counted.calls > answer.calls.length || answer.counted.net > answer.net.length;

  return h(
    "section",
    { class: "timeline", "aria-label": "timeline" },
    h(
      "div",
      { class: "chart__head timeline__head" },
      h("span", { class: "chart__title" }, "timeline"),
      h("span", { class: "text-quiet" }, timelineSaid(answer, first, last)),
      h(
        "span",
        { class: "chart__legend", "aria-hidden": "true" },
        h(LegendItem, { which: "turn", label: "turn" }),
        h(LegendItem, { which: "step", label: "step" }),
        h(LegendItem, { which: "call", label: "call" }),
        failed ? h(LegendItem, { which: "failed", label: "failed" }) : null,
        running ? h(LegendItem, { which: "running", label: "running" }) : null,
        answer.net.length ? h(LegendItem, { which: "net", label: "connection" }) : null,
        axis.folds.length ? h(LegendItem, { which: "fold", label: "pause folded" }) : null,
      ),
      zoomedQuery
        ? h(
            "a",
            {
              class: "link timeline__events",
              href: link.conversation(slug, id, zoomedQuery, "events"),
              title: `What happened in them, in the events: ${zoomedQuery}`,
            },
            `events of ${zoomed.length > 1 ? "turns" : "turn"} ${zoomed.join(", ")}`,
          )
        : null,
      zoom
        ? h(
            "button",
            {
              type: "button",
              class: "btn btn--small",
              onClick: () => setZoom(null),
              title: "Show all of it again (Escape)",
            },
            "zoom out",
          )
        : null,
    ),
    h(
      "div",
      {
        class: "timeline__body",
        ref: body,
        tabIndex: 0,
        role: "group",
        "aria-label": `timeline, ${timelineSaid(answer, first, last)}. Drag across it to zoom in, the arrow keys go from one call to the next, Enter opens it in the events`,
        onKeyDown,
        onBlur: () => setFocused(null),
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
        lanes.map((lane, place) =>
          h(
            "g",
            { key: lane.key, class: cx("timeline__lane", `timeline__lane--${lane.kind}`) },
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
                x: 6,
                y: (tops[place] ?? 0) + laneHeight(lane) / 2,
                "dominant-baseline": "middle",
              },
              h("title", null, lane.title),
              lane.name.length > letters ? `${lane.name.slice(0, letters - 1)}…` : lane.name,
            ),
          ),
        ),
        axis.folds.map((fold) =>
          h("rect", {
            key: `fold-${fold.x}`,
            class: "timeline__fold",
            x: fold.x,
            y: 0,
            width: fold.width,
            height: lanesHeight,
          }),
        ),
        labels.folds.map(({ fold, said }) =>
          h(
            "text",
            {
              key: `fold-said-${fold.x}`,
              class: "timeline__fold-label",
              x: fold.x + fold.width / 2,
              y: lanesHeight + AXIS - 6,
              "text-anchor": "middle",
            },
            said,
          ),
        ),
        labels.ticks.map(({ t, said }) =>
          h(
            "g",
            { key: `tick-${t}` },
            h("line", {
              class: "chart__grid",
              x1: axis.x(t),
              x2: axis.x(t),
              y1: 0,
              y2: lanesHeight,
            }),
            h(
              "text",
              {
                class: "chart__tick",
                x: axis.x(t),
                y: lanesHeight + AXIS - 6,
                "text-anchor": "middle",
              },
              said,
            ),
          ),
        ),
        answer.marks
          .filter((mark) => mark.t >= axis.from && mark.t <= axis.to)
          .map((mark) =>
            h("line", {
              key: `mark-${mark.i}`,
              class: cx("timeline__mark", `timeline__mark--${mark.kind}`),
              x1: axis.x(mark.t),
              x2: axis.x(mark.t),
              y1: 0,
              y2: lanesHeight,
            }),
          ),
        drawn.map((one) => drawnShape(one, tops)),
        lanes.map((lane, place) =>
          lane.kind === "memory" || lane.kind === "cpu"
            ? h("path", {
                key: `area-${lane.key}`,
                class: cx("timeline__area", `timeline__area--${lane.kind}`),
                d: areaOf(
                  health,
                  lane.kind === "memory" ? (point) => point.memory : (point) => point.cpu,
                  lane.kind === "memory" ? memoryTop : cpuTop,
                  axis,
                  tops[place] ?? 0,
                  HEALTH_LANE,
                ),
              })
            : null,
        ),
        shown
          ? h("rect", {
              class: "timeline__pointed",
              x: shown.x0 - 2,
              y: (tops[shown.lane] ?? 0) + 1,
              width: shown.x1 - shown.x0 + 4,
              height: laneHeight(/** @type {Lane} */ (lanes[shown.lane])) - 2,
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
            pointed &&
              (pointed.kind === "turn" || pointedHref(pointed, answer.turns, slug, id)) &&
              "timeline__hit--link",
          ),
          x: names,
          y: 0,
          width: plotWidth,
          height,
          onPointerDown,
          onPointerMove,
          onPointerUp,
          onPointerLeave: () => drag || setPointed(null),
          onDblClick: () => setZoom(null),
        }),
      ),
      h(
        "div",
        {
          class: cx("tooltip", "timeline__tip", tipX > width * 0.6 && "tooltip--left"),
          role: "status",
          "aria-live": "polite",
          hidden: !said,
          style: said ? { "--tip-x": `${tipX}px`, top: `${tipTop + 2}px` } : undefined,
        },
        said
          ? [
              h("div", { class: cx("tooltip__title", said.tone && "text-critical") }, said.title),
              said.rows.map(([name, value], place) =>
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
    cut
      ? h(
          "p",
          { class: "unlisted" },
          `the first ${fmt.count(answer.calls.length)} of ${fmt.plural(answer.counted.calls, "call")} are drawn`,
        )
      : null,
  );
}

/**
 * The shape of something drawn on its lane
 * @param {Pointed} one
 * @param {readonly number[]} tops
 */
function drawnShape(one, tops) {
  const top = tops[one.lane] ?? 0;
  const middle = top + LANE / 2;
  switch (one.kind) {
    case "turn":
      return h(
        "g",
        { key: `turn-${one.of.n}` },
        h("rect", {
          class: "timeline__turn",
          x: one.x0,
          y: top + 3,
          width: one.x1 - one.x0,
          height: LANE - 6,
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
        key: `m-${one.of.i}`,
        class: cx("timeline__glyph", `timeline__glyph--${one.of.kind}`),
        d: `M${(one.x0 + 3).toFixed(1)},${top + 2}l4,7l-4,7l-4,-7z`,
      });
    case "step":
      return h("line", {
        key: `s-${one.t}-${one.x0}`,
        class: "timeline__step",
        x1: one.x0 + 1,
        x2: one.x0 + 1,
        y1: top + 4,
        y2: top + LANE - 4,
      });
    case "call":
      return h("rect", {
        key: `c-${one.of.link}-${one.of.i}`,
        class: cx(
          "timeline__call",
          one.kind === "call" && one.of.lane && "timeline__call--agent",
          one.of.failed && "timeline__call--failed",
          one.of.running && "timeline__call--running",
        ),
        x: one.x0,
        y: middle - BAR / 2,
        width: one.x1 - one.x0,
        height: BAR,
      });
    case "net":
      return h("rect", {
        key: `n-${one.of.link}-${one.of.i}`,
        class: cx("timeline__net", one.of.failed && "timeline__net--failed"),
        x: one.x0 + 1,
        y: middle - BAR / 2,
        width: 2,
        height: BAR,
      });
    default:
      return null;
  }
}
