// What each day spent, as a bar a day split into the groups that spent
// it: the projects or the models by what they cost, the kinds of token
// read and written, or the projects by how long Claude worked for them.
// Over the cost, what the cache saved, drawn hollow: what the day would
// have cost without it. Pointing at a day says each part, the arrow keys
// step from one day to the next, and a click on a day picks it, as in
// the calendar.

import { h } from "preact";
import { useRef, useState } from "preact/hooks";
import { cx, keyStep, stepped } from "../../dom.js";
import * as fmt from "../../format.js";
import { useWidth } from "../../hooks.js";
import { LegendItem, niceTicks, Tooltip } from "../../components/chart.js";
import { OTHERS, dateSaid, nothing } from "./days.js";

/** @import { Day, Did, Group } from "./days.js" */

const MARGIN = { top: 10, right: 8, bottom: 20, left: 52 };
const HEIGHT = 180;
// The width a chart is drawn at before it is measured
const FIRST_WIDTH = 900;
// The widest a day's bar is, and the gap between two where there is room
const MOST_BAR = 28;
const BAR_GAP = 2;
// The fewest pixels between the names of two days under the bars
const NAMES_APART = 56;

/**
 * A part of a day's bar: what it is named, and its place among the
 * colours of the parts, the others' last
 * @typedef {{ name: string, swatch: number | "others" | "saved", of: (day: Day) => number }} Part
 */

/**
 * The parts of the bars of groups, each by its measure on a day, the
 * others' in their own colour
 * @param {readonly Group[]} groups
 * @param {(did: Did) => number} measure
 * @returns {Part[]}
 */
export function partsOf(groups, measure) {
  return groups.map((group, at) => ({
    name: group.name,
    swatch: group.name === OTHERS ? "others" : at + 1,
    of: (day) => measure(group.days.get(day.key) ?? nothing()),
  }));
}

/**
 * The names under the bars: a Monday's date, as far from the one before
 * as there is room
 * @param {readonly Day[]} days
 * @param {number} band
 * @returns {[number, string][]}
 */
export function dayNames(days, band) {
  /** @type {[number, string][]} */
  const names = [];
  let last = -Infinity;
  days.forEach((day, at) => {
    if (day.weekday !== 0 || (at - last) * band < NAMES_APART) return;
    names.push([at, dateSaid(day.date, false)]);
    last = at;
  });
  return names;
}

/**
 * The bars of the days, each split into parts, and the hollow part over
 * them where over is given
 * @param {{ days: readonly Day[], parts: readonly Part[], over?: Part | null, format: (value: number) => string, unit?: number, label: string, picked: string | null, onPick: (day: Day) => void, title: (day: Day) => string }} props
 */
export function Spent({
  days,
  parts,
  over = null,
  format,
  unit = 1,
  label,
  picked,
  onPick,
  title,
}) {
  const body = useRef(/** @type {HTMLDivElement | null} */ (null));
  const width = useWidth(body) || FIRST_WIDTH;
  const [pointed, setPointed] = useState(/** @type {number | null} */ (null));

  const totals = days.map((day) => parts.reduce((sum, part) => sum + part.of(day), 0));
  const tops = days.map((day, at) => (totals[at] ?? 0) + (over ? over.of(day) : 0));
  const top = Math.max(0, ...tops);
  const ticks = niceTicks(top, 4, unit);
  const yMax = ticks.at(-1) || 1;
  const plotWidth = Math.max(1, width - MARGIN.left - MARGIN.right);
  const plotHeight = HEIGHT - MARGIN.top - MARGIN.bottom;
  const band = plotWidth / Math.max(1, days.length);
  const bar = Math.max(1, Math.min(MOST_BAR, band - (band > 4 ? BAR_GAP : 0)));
  /** @param {number} value */
  const y = (value) => MARGIN.top + plotHeight * (1 - value / yMax);
  /** @param {number} at */
  const x = (at) => MARGIN.left + at * band + (band - bar) / 2;

  /** @param {KeyboardEvent} event */
  const onKeyDown = (event) => {
    if (event.key === "Escape") {
      setPointed(null);
      return;
    }
    if (event.key === "Enter" && pointed !== null) {
      const day = days[pointed];
      if (day) onPick(day);
      return;
    }
    const step = keyStep(event.key);
    if (step === null) return;
    event.preventDefault();
    setPointed(stepped(days.length, pointed ?? days.length, step));
  };

  const bars = days.map((day, at) => {
    let base = 0;
    const segments = parts.map((part) => {
      const value = part.of(day);
      if (!(value > 0)) return null;
      const from = base;
      base += value;
      return h("rect", {
        key: part.name,
        class: cx("spent__part", `spent__part--${part.swatch}`),
        x: x(at),
        y: y(base),
        width: bar,
        height: Math.max(0.5, y(from) - y(base)),
      });
    });
    const saved = over ? over.of(day) : 0;
    return h(
      "g",
      { key: day.key, class: cx("spent__day", day.key === picked && "spent__day--picked") },
      segments,
      saved > 0
        ? h("rect", {
            class: "spent__over",
            x: x(at) + 0.5,
            y: y(base + saved) + 0.5,
            width: Math.max(0, bar - 1),
            height: Math.max(0, y(base) - y(base + saved) - 1),
          })
        : null,
    );
  });

  const shown = pointed === null ? null : days[pointed];
  return h(
    "div",
    {
      ref: body,
      class: cx("spent", picked !== null && "spent--picking"),
      tabIndex: 0,
      "aria-label": `${label}, use the arrow keys to read each day`,
      onKeyDown,
      onBlur: () => setPointed(null),
    },
    h(
      "svg",
      {
        class: "chart__svg",
        viewBox: `0 0 ${width} ${HEIGHT}`,
        width,
        height: HEIGHT,
        role: "img",
        "aria-label": label,
        onPointerLeave: () => setPointed(null),
      },
      ticks.map((tick) =>
        h(
          "g",
          { key: tick },
          h("line", {
            class: "chart__grid",
            x1: MARGIN.left,
            x2: width - MARGIN.right,
            y1: y(tick),
            y2: y(tick),
          }),
          h(
            "text",
            {
              class: "chart__tick",
              x: MARGIN.left - 6,
              y: y(tick),
              "text-anchor": "end",
              "dominant-baseline": "central",
            },
            format(tick),
          ),
        ),
      ),
      h("line", {
        class: "chart__axis",
        x1: MARGIN.left,
        x2: width - MARGIN.right,
        y1: y(0),
        y2: y(0),
      }),
      dayNames(days, band).map(([at, name]) =>
        h("text", { key: name + at, class: "chart__tick", x: x(at), y: HEIGHT - 4 }, name),
      ),
      pointed !== null
        ? h("rect", {
            class: "spent__pointed",
            x: MARGIN.left + pointed * band,
            y: MARGIN.top,
            width: band,
            height: plotHeight,
          })
        : null,
      bars,
      days.map((day, at) =>
        h("rect", {
          key: day.key,
          class: "chart__hit",
          x: MARGIN.left + at * band,
          y: MARGIN.top,
          width: band,
          height: plotHeight,
          onPointerEnter: () => setPointed(at),
          onClick: () => onPick(day),
        }),
      ),
    ),
    h(
      Tooltip,
      { x: pointed === null ? null : MARGIN.left + (pointed + 1) * band, width },
      shown
        ? [
            h("div", { class: "tooltip__title" }, title(shown)),
            [...parts, ...(over ? [over] : [])].map((part) => {
              const value = part.of(shown);
              return value > 0
                ? h(
                    "div",
                    { key: part.name, class: "tooltip__row" },
                    h(LegendItem, { which: part.swatch, label: "", family: "spent-swatch" }),
                    h("span", null, part.name),
                    h("span", { class: "tooltip__value" }, format(value)),
                  )
                : null;
            }),
            parts.length > 1
              ? h(
                  "div",
                  { class: "tooltip__row tooltip__row--muted" },
                  h("span", null),
                  h("span", null, "in all"),
                  h("span", { class: "tooltip__value" }, format(totals[pointed ?? 0] ?? 0)),
                )
              : null,
          ]
        : null,
    ),
  );
}

/**
 * The legend of the parts of the bars
 * @param {{ parts: readonly Part[], over?: Part | null }} props
 */
export const SpentLegend = ({ parts, over = null }) =>
  h(
    "div",
    { class: "chart__legend" },
    [...parts, ...(over ? [over] : [])].map((part) =>
      h(LegendItem, { which: part.swatch, label: part.name, family: "spent-swatch" }),
    ),
  );

/**
 * A length of time as the axis says it, in whole hours past one
 * @param {number} seconds
 */
export const hoursSaid = (seconds) =>
  seconds >= 3600 && seconds % 3600 === 0 ? `${seconds / 3600}h` : fmt.duration(seconds);
