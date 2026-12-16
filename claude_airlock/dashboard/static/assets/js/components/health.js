// The health of a session as one board: memory, CPU and processes, and
// once it waited for memory, how much of the time it did, each a row on
// one axis of time. Each row is scaled to what it reached, its limit
// drawn where it is near enough to be seen, and its line takes the colour
// of how near the limit it came, as the meters of top do. Beside each
// row, its latest value and its peak against its limit. Pauses with no
// sample (a session left quiet samples none) are folded, as on the
// timeline. One crosshair runs across the rows and says every value at
// its time, and the programs that ran then where they are given. A drag
// zooms in on what it covers.

import { h } from "preact";
import { useId, useMemo, useRef, useState } from "preact/hooks";
import { useRunTo } from "../clock.js";
import { cx, keyStep, stepped } from "../dom.js";
import * as fmt from "../format.js";
import { useWidth } from "../hooks.js";
import { LegendItem, niceTicks, placeIn, Tooltip } from "./chart.js";
import { childrenOf, drawnTo, topOf } from "./flame.js";
import { axisLabels, foldedAxis } from "./timeline.js";
import { Meter } from "./ui.js";

/** @import { ComponentChildren } from "preact" */
/** @import { HealthPoint, ProcessesAnswer, TreeProgram } from "../types" */
/** @import { Axis } from "./timeline.js" */

// The height of a row and of the axis of time under them, the room of
// the values at the left of a row, and of what is drawn over and under
// its line, in pixels
const SIZE = Object.freeze({
  row: 100,
  axis: 22,
  left: 48,
  right: 10,
  top: 14,
  bottom: 7,
  rise: 7,
});
// A pause of more than FOLDING.after seconds with no sample is folded:
// a sample comes every SAMPLE_EVERY seconds, none while a session is quiet
const FOLDING = Object.freeze({ after: 120, width: 26, share: 0.25, least: 60 });
// The shares of a limit past which a value is near it and at it, those
// of the meters (see Meter)
const LEVELS = Object.freeze({ near: 0.75, at: 0.9 });
const LEVEL_NAMES = /** @type {const} */ (["ok", "near", "at"]);
// A limit is drawn where it is at most so many times the peak: past it,
// the row would be a flat line at its foot
const LIMIT_IN_VIEW = 2;
// How strong the wash under a line is at its foot and at the top
const FILL = Object.freeze({ foot: 0.1, top: 0.42 });
// The room a peak's value takes beside it
const PEAK_ROOM = 48;
// How far apart samples come, in seconds
const SAMPLE_EVERY = 30;
// How far a drag goes before it zooms rather than points
const LEAST_DRAG = 6;
// The latest samples the table lists, and the programs that ran at a
// time the tooltip names
const TABLE_ROWS = 200;
const RUNNING_TOLD = 4;
// The width it is drawn at before it is measured
const FIRST_WIDTH = 900;
// The most of the time a sandbox can have waited for memory, in percent
const ALL_THE_TIME = 100;

/**
 * Memory is read in the binary units its limits are set in
 * @param {number} top
 */
export const memoryUnit = (top) => (top >= 2 ** 30 ? 2 ** 30 : top >= 2 ** 20 ? 2 ** 20 : 1);

/** @param {number} value */
const percent = (value) => fmt.percent(value);

/**
 * A measure of the board: what it is called, its value and its limit in
 * a sample, how a value is written and what a tick is a round number of,
 * what its limit is called, and whether it is shown of samples that have
 * it, every one where it does not say
 * @typedef {object} Measure
 * @property {string} key
 * @property {string} name
 * @property {(point: HealthPoint) => number | null} of
 * @property {(point: HealthPoint) => number | null} limitOf
 * @property {(value: number) => string} format
 * @property {(top: number) => number} [unit]
 * @property {string} limitName
 * @property {boolean} [share] whether the meter says the share of the
 * limit, where its values do not read as one already
 * @property {(points: readonly HealthPoint[]) => boolean} [shown]
 */

/** @type {readonly Measure[]} */
export const MEASURES = Object.freeze([
  {
    key: "memory",
    name: "memory",
    of: (point) => point.memory,
    limitOf: (point) => point.memory_limit,
    format: fmt.memory,
    unit: memoryUnit,
    limitName: "limit",
  },
  {
    key: "cpu",
    name: "cpu",
    of: (point) => point.cpu,
    limitOf: (point) => (fmt.isNumber(point.cpus) ? point.cpus * 100 : null),
    format: percent,
    unit: (top) => (top >= 200 ? 100 : 1),
    limitName: "quota",
  },
  {
    key: "pids",
    name: "processes",
    of: (point) => point.pids,
    limitOf: (point) => point.pids_limit,
    format: fmt.count,
    limitName: "limit",
  },
  {
    key: "stalled",
    name: "waiting for memory",
    of: (point) => point.stalled,
    limitOf: () => ALL_THE_TIME,
    format: percent,
    limitName: "all the time",
    share: false,
    // Shown once the sandbox waited for memory at all
    shown: (points) => points.some((point) => (point.stalled ?? 0) > 0),
  },
]);

/**
 * A row of the board: its measure, its values in time, its latest limit,
 * its peak and its latest value
 * @typedef {{ measure: Measure, values: [number, number][], limit: number | null, peak: [number, number] | null, last: [number, number] | null }} Row
 */

/**
 * The rows of samples, in time, a row for each measure they have
 * @param {readonly HealthPoint[]} points
 * @returns {Row[]}
 */
export function rowsOf(points) {
  return MEASURES.filter((measure) =>
    measure.shown ? measure.shown(points) : points.some((point) => fmt.isNumber(measure.of(point))),
  ).map((measure) => {
    /** @type {[number, number][]} */
    const values = [];
    /** @type {number | null} */
    let limit = null;
    /** @type {[number, number] | null} */
    let peak = null;
    for (const point of points) {
      const value = measure.of(point);
      const bound = measure.limitOf(point);
      if (fmt.isNumber(bound)) limit = bound;
      if (!fmt.isNumber(value)) continue;
      values.push([point.t, value]);
      if (!peak || value > peak[1]) peak = [point.t, value];
    }
    return { measure, values, limit, peak, last: values.at(-1) ?? null };
  });
}

/**
 * The scale of a row: its ticks up to what it reached, or up to its
 * limit where that is near enough to be seen, see LIMIT_IN_VIEW, each a
 * round number of the unit of its top
 * @param {number} peak
 * @param {number | null} limit
 * @param {(top: number) => number} [unitOf]
 */
export function scaleOf(peak, limit, unitOf) {
  const limitShown = fmt.isNumber(limit) && limit > 0 && limit <= Math.max(0, peak) * LIMIT_IN_VIEW;
  const top = limitShown ? Math.max(peak, limit) : peak;
  const unit = unitOf ? unitOf(top) : 1;
  const ticks = niceTicks(top, 2, unit);
  return { ticks, yMax: ticks.at(-1) || unit, limitShown };
}

/**
 * How near its limit a value is: 0 well under it, or of no limit, 1 near
 * it, 2 at it, see LEVELS
 * @param {number} value
 * @param {number | null} limit
 */
export function levelOf(value, limit) {
  if (!fmt.isNumber(limit) || limit <= 0) return 0;
  const share = value / limit;
  return share >= LEVELS.at ? 2 : share >= LEVELS.near ? 1 : 0;
}

/**
 * The stops of the colours of a row from its foot (0) to its top (1):
 * each level from the value it starts at, a sharp change at each
 * @param {number | null} limit
 * @param {number} yMax
 * @returns {{ offset: number, level: number }[]}
 */
export function levelStops(limit, yMax) {
  const stops = [{ offset: 0, level: 0 }];
  if (fmt.isNumber(limit) && limit > 0 && yMax > 0) {
    for (const [share, level] of /** @type {const} */ ([
      [LEVELS.near, 1],
      [LEVELS.at, 2],
    ])) {
      const offset = (share * limit) / yMax;
      if (offset < 1) stops.push({ offset, level: level - 1 }, { offset, level });
    }
  }
  stops.push({ offset: 1, level: stops.at(-1)?.level ?? 0 });
  return stops;
}

/**
 * Values in time cut where no sample came for more than after seconds,
 * a line drawn of each part
 * @param {readonly [number, number][]} values
 * @param {number} after
 */
export function segmentsOf(values, after) {
  /** @type {[number, number][][]} */
  const segments = [];
  /** @type {[number, number][]} */
  let current = [];
  for (const pair of values) {
    const before = current.at(-1);
    if (before && pair[0] - before[0] > after) {
      segments.push(current);
      current = [];
    }
    current.push(pair);
  }
  if (current.length) segments.push(current);
  return segments;
}

/**
 * The spans of time samples came in, as the axis folds what is between
 * @param {readonly number[]} times in order
 * @param {number} after
 * @returns {[number, number][]}
 */
export const spansOf = (times, after) =>
  segmentsOf(
    times.map((t) => /** @type {[number, number]} */ ([t, 0])),
    after,
  ).map((part) => [part[0]?.[0] ?? 0, part.at(-1)?.[0] ?? 0]);

/**
 * Of a part of a line, what is within a span of time, cut where it
 * crosses either end at the value it has there
 * @param {readonly [number, number][]} part
 * @param {number} from
 * @param {number} to
 * @returns {[number, number][]}
 */
export function within(part, from, to) {
  /** @type {[number, number][]} */
  const kept = [];
  /**
   * The value at a time between two samples
   * @param {[number, number]} one
   * @param {[number, number]} other
   * @param {number} t
   * @returns {[number, number]}
   */
  const at = (one, other, t) => [
    t,
    one[1] + ((other[1] - one[1]) * (t - one[0])) / (other[0] - one[0] || 1),
  ];
  part.forEach((pair, place) => {
    const before = part[place - 1];
    if (before && before[0] < from && pair[0] > from) kept.push(at(before, pair, from));
    if (pair[0] >= from && pair[0] <= to) kept.push(pair);
    if (before && before[0] < to && pair[0] > to) kept.push(at(before, pair, to));
  });
  return kept;
}

/**
 * A line of more samples than pixels thinned to the lowest and the
 * highest of each pixel, in time, so that no spike is lost
 * @param {readonly [number, number][]} part
 * @param {(t: number) => number} x
 */
export function thinned(part, x) {
  const first = part[0];
  const last = part.at(-1);
  if (!first || !last || part.length <= 2 * Math.abs(x(last[0]) - x(first[0])) + 2) return part;
  /** @type {[number, number][]} */
  const kept = [];
  /** @type {[number, number][]} */
  let pixel = [];
  let column = Math.floor(x(first[0]));
  const flush = () => {
    if (!pixel.length) return;
    let low = pixel[0];
    let high = pixel[0];
    for (const pair of pixel) {
      if (low && pair[1] < low[1]) low = pair;
      if (high && pair[1] > high[1]) high = pair;
    }
    const pair = [low, high]
      .filter(/** @returns {one is [number, number]} */ (one) => one !== undefined)
      .sort((one, other) => one[0] - other[0]);
    for (const one of pair) if (kept.at(-1) !== one) kept.push(one);
    pixel = [];
  };
  for (const pair of part) {
    const here = Math.floor(x(pair[0]));
    if (here !== column) {
      flush();
      column = here;
    }
    pixel.push(pair);
  }
  flush();
  return kept;
}

/**
 * The programs of a tree and what each started, with those at its top
 * that run all along (see topOf), for runningAt
 * @param {readonly TreeProgram[]} programs
 */
export function treeOf(programs) {
  const { children, roots } = childrenOf(programs);
  return { programs, children, above: new Set([...roots, ...topOf(roots, children)]) };
}

/**
 * The programs that ran in a span of time, those with nothing that ran
 * then under them alone, the latest started first: what the session was
 * doing then, not the programs at the top of the tree. A sample's CPU is
 * of the time since the sample before it, its span.
 * @param {ReturnType<typeof treeOf>} tree
 * @param {number} from
 * @param {number} to
 * @param {number} end what a program whose end is not known ran to
 */
export function runningIn({ programs, children, above }, from, to, end) {
  const running = programs
    .map((one, place) => ({ one, place }))
    .filter(({ one, place }) => !above.has(place) && one.t <= to && from <= drawnTo(one, end));
  const busy = new Set(running.map(({ place }) => place));
  return running
    .filter(({ place }) => !(children[place] ?? []).some((child) => busy.has(child)))
    .sort((one, other) => other.one.t - one.one.t)
    .map(({ one }) => one);
}

/**
 * Programs of the same call, name and command line as one, with how many
 * ran: the workers of a test run are one line, not all the lines there
 * are room for. In the order the first of each came
 * @param {readonly TreeProgram[]} running
 */
export function alikeOf(running) {
  /** @type {Map<string, { one: TreeProgram, times: number, failed: boolean }>} */
  const alike = new Map();
  for (const one of running) {
    const key = JSON.stringify([one.call, one.name, one.line]);
    const seen = alike.get(key);
    if (seen) {
      seen.times += 1;
      seen.failed = seen.failed || one.failed;
    } else alike.set(key, { one, times: 1, failed: one.failed });
  }
  return [...alike.values()];
}

/**
 * What a value is against its limit, as the tooltip says it
 * @param {Row} row
 * @param {number} value
 */
function againstLimit(row, value) {
  const { limit, measure } = row;
  if (!fmt.isNumber(limit) || limit <= 0) return "";
  return `${fmt.percent((value / limit) * 100)} of ${measure.format(limit)}`;
}

/**
 * The gradient of a row's line or wash: the colours of its levels from
 * its foot to its top, the wash fading towards the foot
 * @param {{ id: string, stops: readonly { offset: number, level: number }[], foot: number, top: number, wash: boolean }} props
 */
function Levels({ id, stops, foot, top, wash }) {
  return h(
    "linearGradient",
    { id, gradientUnits: "userSpaceOnUse", x1: 0, x2: 0, y1: foot, y2: top },
    stops.map((stop, place) =>
      h("stop", {
        key: place,
        class: `health__stop--${LEVEL_NAMES[stop.level] ?? "ok"}`,
        offset: stop.offset,
        "stop-opacity": wash ? FILL.foot + (FILL.top - FILL.foot) * stop.offset : 1,
      }),
    ),
  );
}

/**
 * A row of the board drawn: its grid, its folds, its limit, its line and
 * wash in the colours of its levels, its peak marked, and where the
 * crosshair is, its value. children: what is drawn over it all
 * @param {{ row: Row, axis: Axis, width: number, at: number | null, id: string, until: number | null, live: boolean, children?: ComponentChildren }} props
 */
function RowPlot({ row, axis, width, at, id, until, live, children }) {
  const { measure, values, limit, peak } = row;
  const { ticks, yMax, limitShown } = scaleOf(peak?.[1] ?? 0, limit, measure.unit);
  const foot = SIZE.row - SIZE.bottom;
  const height = foot - SIZE.top;
  /** @param {number} value */
  const y = (value) => foot - (Math.min(value, yMax) / yMax) * height;
  const stops = levelStops(limit, yMax);
  const parts = segmentsOf(values, FOLDING.after)
    .map((part) => thinned(within(part, axis.from, axis.to), axis.x))
    .filter((part) => part.length > 0);
  const line = (/** @type {readonly [number, number][]} */ part) =>
    part
      .map(([t, v], place) => `${place ? "L" : "M"}${axis.x(t).toFixed(1)},${y(v).toFixed(1)}`)
      .join("");
  const area = (/** @type {readonly [number, number][]} */ part) => {
    const first = part[0];
    const last = part.at(-1);
    if (!first || !last) return "";
    return `${line(part)}L${axis.x(last[0]).toFixed(1)},${foot}L${axis.x(first[0]).toFixed(1)},${foot}Z`;
  };
  const value = at === null ? undefined : values.find(([t]) => t === at)?.[1];
  const peakShown = peak && peak[1] > 0 && peak[0] >= axis.from && peak[0] <= axis.to;
  const peakX = peakShown ? axis.x(peak[0]) : 0;
  const end = row.last;
  return h(
    "svg",
    {
      class: "health__svg",
      viewBox: `0 0 ${width} ${SIZE.row}`,
      width,
      height: SIZE.row,
      "aria-hidden": "true",
    },
    h(
      "defs",
      null,
      h(Levels, { id: `${id}-line`, stops, foot, top: SIZE.top, wash: false }),
      h(Levels, { id: `${id}-wash`, stops, foot, top: SIZE.top, wash: true }),
    ),
    axis.folds.map((fold) =>
      h("rect", {
        key: `fold-${fold.x}`,
        class: "health__fold",
        x: fold.x,
        y: SIZE.top - 4,
        width: fold.width,
        height: foot - SIZE.top + 4,
      }),
    ),
    ticks.map((tick) =>
      h(
        "g",
        { key: tick },
        h("line", {
          class: tick ? "chart__grid" : "chart__axis",
          x1: SIZE.left,
          x2: width - SIZE.right,
          y1: y(tick),
          y2: y(tick),
        }),
        h(
          "text",
          {
            class: "chart__tick",
            x: SIZE.left - 6,
            y: y(tick),
            "text-anchor": "end",
            "dominant-baseline": "middle",
          },
          measure.format(tick),
        ),
      ),
    ),
    h("text", { class: "health__label", x: SIZE.left + 4, y: SIZE.top - 2 }, measure.name),
    limitShown && fmt.isNumber(limit)
      ? h("line", {
          class: "chart__limit",
          x1: SIZE.left,
          x2: width - SIZE.right,
          y1: y(limit),
          y2: y(limit),
        })
      : null,
    parts.map((part, place) =>
      h(
        "g",
        { key: place },
        h("path", { class: "health__wash", d: area(part), fill: `url(#${id}-wash)` }),
        h("path", { class: "health__line", d: line(part), stroke: `url(#${id}-line)` }),
      ),
    ),
    peakShown
      ? h(
          "g",
          { class: cx("health__peak", `health__peak--${LEVEL_NAMES[levelOf(peak[1], limit)]}`) },
          h("circle", { cx: peakX, cy: y(peak[1]), r: 2.5 }),
          // Beside the peak, where the line has fallen away from it, to
          // its left near the right edge
          h(
            "text",
            {
              x: peakX > width - SIZE.right - PEAK_ROOM ? peakX - 6 : peakX + 6,
              y: y(peak[1]),
              "dominant-baseline": "central",
              "text-anchor": peakX > width - SIZE.right - PEAK_ROOM ? "end" : "start",
            },
            measure.format(peak[1]),
          ),
        )
      : null,
    live && end && end[0] >= axis.from && end[0] <= axis.to
      ? h("circle", {
          class: cx("health__end", `health__end--${LEVEL_NAMES[levelOf(end[1], limit)]}`),
          cx: axis.x(end[0]),
          cy: y(end[1]),
          r: 3,
        })
      : null,
    until !== null && until <= axis.to
      ? h("line", {
          class: "health__now",
          x1: axis.x(until),
          x2: axis.x(until),
          y1: SIZE.top - 4,
          y2: foot,
        })
      : null,
    at !== null && at >= axis.from && at <= axis.to
      ? h(
          "g",
          null,
          h("line", {
            class: "chart__crossline",
            x1: axis.x(at),
            x2: axis.x(at),
            y1: SIZE.top - 4,
            y2: foot,
          }),
          fmt.isNumber(value)
            ? h("circle", {
                class: cx("health__dot", `health__dot--${LEVEL_NAMES[levelOf(value, limit)]}`),
                cx: axis.x(at),
                cy: y(value),
                r: 3.5,
              })
            : null,
        )
      : null,
    children,
  );
}

/**
 * What a row says beside it: its name, its latest value, and its peak
 * against its limit as a meter
 * @param {{ row: Row, live: boolean, first: number, last: number }} props
 */
function Readout({ row, live, first, last }) {
  const { measure, peak, limit } = row;
  return h(
    "div",
    { class: "health__readout" },
    h(
      "div",
      { class: "health__head" },
      h("span", { class: "health__name" }, measure.name),
      row.last
        ? h(
            "span",
            { class: "health__latest" },
            h("span", { class: "text-quiet" }, live ? "now " : "last "),
            measure.format(row.last[1]),
          )
        : null,
    ),
    h(Meter, {
      label: `${measure.name} at its peak, against its ${measure.limitName}`,
      used: peak?.[1] ?? null,
      limit,
      format: measure.format,
      share: measure.share ?? true,
      wide: true,
    }),
    peak
      ? h(
          "div",
          { class: "health__when text-quiet" },
          `peak at ${fmt.timeAmong(peak[0], first, last)}`,
        )
      : null,
  );
}

/**
 * The samples as a table, the latest first, a column for each row
 * @param {{ points: readonly HealthPoint[], rows: readonly Row[], first: number, last: number }} props
 */
function HealthTable({ points, rows, first, last }) {
  const shown = points.slice(-TABLE_ROWS).reverse();
  return h(
    "div",
    { class: "table-wrap health__table" },
    h(
      "table",
      { class: "table table--compact" },
      h("caption", { class: "visually-hidden" }, `health, the latest ${shown.length} samples`),
      h(
        "thead",
        null,
        h(
          "tr",
          null,
          h("th", { scope: "col" }, "time"),
          rows.map((row) => h("th", { scope: "col", class: "num" }, row.measure.name)),
        ),
      ),
      h(
        "tbody",
        null,
        shown.map((point) =>
          h(
            "tr",
            { key: point.t },
            h("td", { class: "num" }, fmt.timeAmong(point.t, first, last)),
            rows.map((row) => {
              const value = row.measure.of(point);
              return h(
                "td",
                { class: "num" },
                fmt.isNumber(value) ? row.measure.format(value) : fmt.NONE,
              );
            }),
          ),
        ),
      ),
    ),
  );
}

/**
 * What the tooltip of a time says: each value against its limit, and the
 * programs that ran in the span of the sample, each under why the call it
 * ran under was made
 * @param {{ point: HealthPoint, rows: readonly Row[], running: readonly TreeProgram[] | null, span: number, calls: ProcessesAnswer["calls"], first: number, last: number }} props
 */
function TimeTold({ point, rows, running, span, calls, first, last }) {
  const alike = running ? alikeOf(running) : [];
  const told = alike.slice(0, RUNNING_TOLD);
  /** @type {Map<string, typeof told>} */
  const byCall = new Map();
  for (const one of told) byCall.set(one.one.call, [...(byCall.get(one.one.call) ?? []), one]);
  return [
    h("div", { class: "tooltip__title" }, fmt.timeAmong(point.t, first, last)),
    rows.map((row) => {
      const value = row.measure.of(point);
      return h(
        "div",
        { key: row.measure.key, class: "tooltip__row health__tip-row" },
        h("span", {
          class: cx(
            "health-swatch",
            `health-swatch--${LEVEL_NAMES[fmt.isNumber(value) ? levelOf(value, row.limit) : 0]}`,
          ),
          "aria-hidden": "true",
        }),
        h("span", { class: "tooltip__name" }, row.measure.name),
        h(
          "span",
          { class: "tooltip__value" },
          fmt.isNumber(value) ? row.measure.format(value) : fmt.NONE,
        ),
        h("span", { class: "health__share" }, fmt.isNumber(value) ? againstLimit(row, value) : ""),
      );
    }),
    running === null
      ? null
      : h(
          "div",
          { class: "health__running" },
          h(
            "div",
            { class: "tooltip__title" },
            running.length
              ? `ran in the ${fmt.duration(span)} before`
              : `no command ran in the ${fmt.duration(span)} before`,
          ),
          [...byCall].map(([call, programs]) => {
            const why = calls[call]?.why;
            return h(
              "div",
              { key: call || "none" },
              why ? h("div", { class: "why health__why" }, why) : null,
              programs.map(({ one, times, failed }, place) =>
                h(
                  "div",
                  { key: place, class: "health__program" },
                  h(
                    "span",
                    { class: cx("health__program-name", failed && "text-critical") },
                    times > 1 ? `${one.name} ×${fmt.count(times)}` : one.name,
                  ),
                  h("span", { class: "health__program-line" }, one.line),
                ),
              ),
            );
          }),
          alike.length > told.length
            ? h("div", { class: "text-quiet" }, `${fmt.count(alike.length - told.length)} more`)
            : null,
        ),
  ];
}

/**
 * The health of a session as one board, see the top of this file. empty:
 * what it says without any sample. runsOn: whether its time runs on to
 * now past its latest sample, of a session that runs and is followed.
 * processes: the programs of its conversation, for the tooltip to say
 * those that ran at a time, none where not read.
 * @param {{ points: readonly HealthPoint[], empty?: string, runsOn?: boolean, processes?: ProcessesAnswer | null }} props
 */
export function HealthBoard({
  points: given,
  empty = "no samples yet",
  runsOn = false,
  processes = null,
}) {
  const id = useId();
  const plots = useRef(/** @type {HTMLDivElement | null} */ (null));
  const width = useWidth(plots) || FIRST_WIDTH;
  const [asTable, setAsTable] = useState(false);
  const [zoom, setZoom] = useState(/** @type {[number, number] | null} */ (null));
  const [pointed, setPointed] = useState(/** @type {number | null} */ (null));
  const [drag, setDrag] = useState(/** @type {{ x0: number, x1: number } | null} */ (null));
  const perPixel = useRef(1);

  const points = useMemo(
    () =>
      given.every((one, place) => place === 0 || (given[place - 1]?.t ?? 0) <= one.t)
        ? given
        : [...given].sort((one, other) => one.t - other.t),
    [given],
  );
  const rows = useMemo(() => rowsOf(points), [points]);
  const tree = useMemo(() => (processes ? treeOf(processes.programs) : null), [processes]);
  const times = useMemo(() => points.map((point) => point.t), [points]);
  const until = useRunTo(runsOn && !zoom, perPixel);
  const plotWidth = Math.max(1, width - SIZE.left - SIZE.right);
  const spans = useMemo(() => {
    const found = spansOf(times, FOLDING.after);
    return until === null ? found : [...found, /** @type {[number, number]} */ ([until, until])];
  }, [times, until]);
  const axis = useMemo(
    () => foldedAxis(spans, zoom, SIZE.left, plotWidth, FOLDING),
    [spans, zoom, plotWidth],
  );
  perPixel.current = axis.scale > 0 ? 1 / axis.scale : 1;
  const first = times[0] ?? axis.from;
  const last = Math.max(times.at(-1) ?? first, until ?? -Infinity);
  const labels = useMemo(
    () => axisLabels(axis, (t) => fmt.timeAmong(t, first, last), width),
    [axis, first, last, width],
  );

  if (!rows.length) {
    return h(
      "figure",
      { class: "chart health" },
      h("figcaption", { class: "chart__head" }, h("span", { class: "chart__title" }, "health")),
      h("div", { class: "chart__empty" }, empty),
    );
  }

  const index = pointed === null ? -1 : times.indexOf(pointed);
  const point = index < 0 ? null : (points[index] ?? null);
  const end = processes ? Math.max(processes.end ?? last, until ?? -Infinity) : last;
  // The span of the pointed sample: since the one before, or as long as
  // samples come apart, never across a pause that is folded
  const before = index > 0 ? points[index - 1]?.t : undefined;
  const span = point ? Math.min(FOLDING.after, point.t - (before ?? point.t - SAMPLE_EVERY)) : 0;
  const running = point && tree ? runningIn(tree, point.t - span, point.t, end) : null;

  /**
   * The time of the sample nearest a place of a row, within the zoom
   * @param {PointerEvent} event
   */
  const nearest = (event) => {
    const svg = /** @type {Element} */ (event.currentTarget).closest("svg");
    const { x } = placeIn(/** @type {SVGSVGElement | null} */ (svg), event, width);
    let best = null;
    for (const t of times) {
      if (t < axis.from || t > axis.to) continue;
      if (best === null || Math.abs(axis.x(t) - x) < Math.abs(axis.x(best) - x)) best = t;
    }
    return { x, t: best };
  };
  /** @param {PointerEvent} event */
  const onPointerDown = (event) => {
    if (event.button !== 0) return;
    /** @type {Element} */ (event.currentTarget).setPointerCapture(event.pointerId);
    const { x } = nearest(event);
    setDrag({ x0: x, x1: x });
  };
  /** @param {PointerEvent} event */
  const onPointerMove = (event) => {
    const found = nearest(event);
    if (drag)
      setDrag({ ...drag, x1: Math.max(SIZE.left, Math.min(SIZE.left + plotWidth, found.x)) });
    setPointed(found.t);
  };
  /** @param {PointerEvent} event */
  const onPointerUp = (event) => {
    if (!drag) return;
    const { x } = nearest(event);
    setDrag(null);
    if (Math.abs(x - drag.x0) < LEAST_DRAG) return;
    const from = axis.t(Math.min(x, drag.x0));
    const to = axis.t(Math.max(x, drag.x0));
    if (to > from) setZoom([from, to]);
  };
  /** @param {KeyboardEvent} event */
  const onKeyDown = (event) => {
    if (event.key === "Escape") {
      if (pointed !== null) setPointed(null);
      else if (zoom) setZoom(null);
      else return;
      event.preventDefault();
      return;
    }
    const step = keyStep(event.key);
    if (step === null) return;
    event.preventDefault();
    const shown = times.filter((t) => t >= axis.from && t <= axis.to);
    const at = pointed === null ? -1 : shown.indexOf(pointed);
    setPointed(shown[stepped(shown.length, at, step)] ?? null);
  };

  const levels = new Set(
    rows.flatMap((row) => (row.peak ? [levelOf(row.peak[1], row.limit)] : [])),
  );
  const crossX = point ? axis.x(point.t) : null;
  return h(
    "figure",
    { class: "chart health", "aria-labelledby": `${id}-title` },
    h(
      "figcaption",
      { class: "chart__head" },
      h("span", { class: "chart__title", id: `${id}-title` }, "health"),
      h(
        "div",
        { class: "chart__legend" },
        levels.has(1)
          ? h(LegendItem, {
              which: "near",
              label: "past 75% of its limit",
              family: "health-swatch",
            })
          : null,
        levels.has(2)
          ? h(LegendItem, { which: "at", label: "past 90%", family: "health-swatch" })
          : null,
        rows.some((row) => scaleOf(row.peak?.[1] ?? 0, row.limit, row.measure.unit).limitShown)
          ? h(LegendItem, { which: "limit", label: "limit" })
          : null,
        axis.folds.length
          ? h(LegendItem, { which: "fold", label: "no samples, folded", family: "health-swatch" })
          : null,
      ),
      zoom
        ? h(
            "button",
            {
              type: "button",
              class: "btn btn--sm",
              onClick: () => setZoom(null),
              title: "Show all of it again (Escape)",
            },
            "zoom out",
          )
        : null,
      h(
        "button",
        {
          class: "btn btn--sm",
          type: "button",
          "aria-pressed": String(asTable),
          title: asTable ? "Show the samples as a chart" : "Show the samples as a table",
          onClick: () => setAsTable(!asTable),
        },
        asTable ? "chart" : "table",
      ),
    ),
    asTable
      ? h(HealthTable, { points, rows, first, last })
      : h(
          "div",
          {
            class: "health__body",
            style: { "--health-row": `${SIZE.row}px`, "--health-axis": `${SIZE.axis}px` },
          },
          h(
            "div",
            { class: "health__readouts" },
            rows.map((row) => h(Readout, { key: row.measure.key, row, live: runsOn, first, last })),
          ),
          h(
            "div",
            {
              ref: plots,
              class: cx("health__plots", drag && "health__plots--dragging"),
              tabIndex: 0,
              role: "group",
              "aria-label": `health, ${rows.map((row) => `${row.measure.name} at most ${row.peak ? row.measure.format(row.peak[1]) : fmt.NONE}`).join(", ")}. The arrow keys read each sample, a drag across zooms in, Escape zooms out`,
              onKeyDown,
              onBlur: () => setPointed(null),
            },
            rows.map((row, place) =>
              h(
                "div",
                { key: row.measure.key, class: "health__row" },
                h(
                  RowPlot,
                  {
                    row,
                    axis,
                    width,
                    at: point?.t ?? null,
                    id: `${id}-${place}`,
                    until,
                    live: runsOn,
                  },
                  drag
                    ? h("rect", {
                        class: "health__drag",
                        x: Math.min(drag.x0, drag.x1),
                        y: 0,
                        width: Math.abs(drag.x1 - drag.x0),
                        height: SIZE.row,
                      })
                    : null,
                  h("rect", {
                    class: "chart__hit",
                    x: SIZE.left,
                    y: 0,
                    width: plotWidth,
                    height: SIZE.row,
                    onPointerDown,
                    onPointerMove,
                    onPointerUp,
                    onPointerCancel: () => setDrag(null),
                    onPointerLeave: () => drag || setPointed(null),
                    onDblClick: () => setZoom(null),
                  }),
                ),
              ),
            ),
            h(
              "svg",
              {
                class: "health__axis",
                viewBox: `0 0 ${width} ${SIZE.axis}`,
                width,
                height: SIZE.axis,
                "aria-hidden": "true",
              },
              labels.folds.map(({ fold, said }) =>
                h(
                  "text",
                  {
                    key: `fold-${fold.x}`,
                    class: "timeline__fold-label",
                    x: fold.x + fold.width / 2,
                    y: SIZE.axis - SIZE.rise,
                    "text-anchor": "middle",
                  },
                  said,
                ),
              ),
              labels.ticks.map(({ t, said }) =>
                h(
                  "text",
                  {
                    key: `tick-${t}`,
                    class: "chart__tick",
                    x: axis.x(t),
                    y: SIZE.axis - SIZE.rise,
                    "text-anchor": "middle",
                  },
                  said,
                ),
              ),
            ),
            h(
              Tooltip,
              { x: crossX, width, className: "health__tip" },
              point
                ? h(TimeTold, {
                    point,
                    rows,
                    running,
                    span,
                    calls: processes?.calls ?? {},
                    first,
                    last,
                  })
                : null,
            ),
          ),
        ),
  );
}
