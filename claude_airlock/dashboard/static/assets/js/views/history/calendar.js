// The history's two grids of shaded cells, one row a weekday each: the
// calendar, a column a week, a cell a day, and the hours of the week, a
// column an hour, each cell what was done in that hour of that weekday
// over every week. A cell is as dark as its measure, in quarters of the
// cells that did something (see shadesOf of days.js). Pointing at a cell
// says what was done in it, the arrow keys step from one to the next,
// and a click on a day, or Enter, picks it.

import { h } from "preact";
import { useState } from "preact/hooks";
import { cx } from "../../dom.js";
import { Tooltip } from "../../components/chart.js";
import { DAY_HOURS, MONTHS, WEEK_DAYS, WEEKDAYS, shadeOf, shadesOf, weeksOf } from "./days.js";

/** @import { ComponentChildren } from "preact" */
/** @import { Day, Did } from "./days.js" */

// A cell's gap, the room of the weekdays' names, and of the names over
// the columns, in pixels
const GAP = 3;
const ROW_NAMES = 30;
const COLUMN_NAMES = 16;
// The hours named over their columns
const HOURS_NAMED = [0, 6, 12, 18];
// The fewest pixels between the names of two months
const MONTHS_APART = 28;
// How far each arrow key steps among the cells, in columns and in rows
/** @type {Readonly<Record<string, readonly [number, number]>>} */
const MOVES = {
  ArrowLeft: [-1, 0],
  ArrowRight: [1, 0],
  ArrowUp: [0, -1],
  ArrowDown: [0, 1],
};
// The sizes of a cell, the least side by side and the most
const LEAST_CELL = 11;
const MOST_CELL = 22;
const SMALLEST_CELL = 8;

/**
 * The last cell of a grid there is: of its last column, the lowest
 * @param {number} columns
 * @param {(column: number, row: number) => boolean} exists
 * @returns {[number, number] | null}
 */
function lastCell(columns, exists) {
  for (let column = columns - 1; column >= 0; column -= 1) {
    for (let row = WEEK_DAYS - 1; row >= 0; row -= 1) {
      if (exists(column, row)) return [column, row];
    }
  }
  return null;
}

/**
 * A cell of a grid: its shade, 0 for none and null for no cell, what a
 * pointer over it says, and whether it is picked
 * @typedef {{ shade: number | null, tip: ComponentChildren, picked?: boolean }} Cell
 */

/**
 * A grid of cells, a column of weekdays each: what each cell is, the
 * names over the columns at their place, the size of a cell, whether the
 * weekdays are named at the left, and what a click on a cell does
 * @param {{ columns: number, cellAt: (column: number, row: number) => Cell, names: readonly [number, string][], cell: number, rowNames: boolean, label: string, onPick?: (column: number, row: number) => void }} props
 */
export function HeatGrid({ columns, cellAt, names, cell, rowNames, label, onPick }) {
  const [pointed, setPointed] = useState(/** @type {[number, number] | null} */ (null));
  const left = rowNames ? ROW_NAMES : 0;
  const pitch = cell + GAP;
  const width = left + columns * pitch;
  const height = COLUMN_NAMES + WEEK_DAYS * pitch;

  /** @param {number} column @param {number} row */
  const exists = (column, row) =>
    column >= 0 &&
    column < columns &&
    row >= 0 &&
    row < WEEK_DAYS &&
    cellAt(column, row).shade !== null;

  /** @param {KeyboardEvent} event */
  const onKeyDown = (event) => {
    if (event.key === "Escape") {
      setPointed(null);
      return;
    }
    if (event.key === "Enter" && pointed && onPick) {
      event.preventDefault();
      onPick(...pointed);
      return;
    }
    const move = MOVES[event.key];
    if (!move) return;
    event.preventDefault();
    if (!pointed) {
      setPointed(lastCell(columns, exists));
      return;
    }
    /** @type {[number, number]} */
    const next = [pointed[0] + move[0], pointed[1] + move[1]];
    if (exists(...next)) setPointed(next);
  };

  const shown = pointed ? cellAt(...pointed) : null;
  const cells = [];
  for (let column = 0; column < columns; column += 1) {
    for (let row = 0; row < WEEK_DAYS; row += 1) {
      const one = cellAt(column, row);
      if (one.shade === null) continue;
      const isPointed = pointed?.[0] === column && pointed[1] === row;
      cells.push(
        h("rect", {
          key: `${column}-${row}`,
          class: cx(
            "heat",
            `heat--${one.shade}`,
            one.picked && "heat--picked",
            isPointed && "heat--pointed",
          ),
          x: left + column * pitch,
          y: COLUMN_NAMES + row * pitch,
          width: cell,
          height: cell,
          onPointerEnter: () => setPointed([column, row]),
          onClick: onPick ? () => onPick(column, row) : undefined,
        }),
      );
    }
  }
  return h(
    "div",
    {
      class: "heatgrid",
      tabIndex: 0,
      "aria-label": `${label}, use the arrow keys to read each cell`,
      onKeyDown,
      onPointerLeave: () => setPointed(null),
      onBlur: () => setPointed(null),
    },
    h(
      "svg",
      {
        class: "heatgrid__svg",
        width,
        height,
        viewBox: `0 0 ${width} ${height}`,
        role: "img",
        "aria-label": label,
      },
      rowNames
        ? WEEKDAYS.map((name, row) =>
            h(
              "text",
              {
                key: name,
                class: "heatgrid__name",
                x: 0,
                y: COLUMN_NAMES + row * pitch + cell / 2,
                "dominant-baseline": "central",
              },
              name,
            ),
          )
        : null,
      names.map(([column, name]) =>
        h(
          "text",
          {
            key: `c${column}`,
            class: "heatgrid__name",
            x: left + column * pitch,
            y: COLUMN_NAMES - 5,
          },
          name,
        ),
      ),
      cells,
    ),
    h(
      Tooltip,
      {
        x: pointed ? left + pointed[0] * pitch + cell : null,
        width,
        top: pointed ? COLUMN_NAMES + (pointed[1] + 1) * pitch : undefined,
      },
      shown?.tip,
    ),
  );
}

/**
 * What a pointer over a cell says: its title and a line for each figure
 * @param {{ title: string, rows: readonly ([string, string] | null)[] }} props
 */
export const CellTip = ({ title, rows }) => [
  h("div", { class: "tooltip__title" }, title),
  rows.map((row) =>
    row
      ? h(
          "div",
          { class: "tooltip__row tooltip__row--pair" },
          h("span", null, row[0]),
          h("span", { class: "tooltip__value" }, row[1]),
        )
      : null,
  ),
];

/**
 * The names over the calendar's weeks: the month where it starts, and
 * the first week's, as far from the one before as there is room
 * @param {readonly Day[][]} weeks
 * @param {number} pitch
 * @returns {[number, string][]}
 */
export function monthNames(weeks, pitch) {
  /** @type {[number, string][]} */
  const names = [];
  let last = -Infinity;
  weeks.forEach((week, column) => {
    const starts = week.find((day) => day.date.getDate() === 1) ?? (column === 0 ? week[0] : null);
    if (!starts || (column - last) * pitch < MONTHS_APART) return;
    names.push([column, MONTHS[starts.date.getMonth()] ?? ""]);
    last = column;
  });
  return names;
}

/**
 * The calendar: a column a week, a cell a day as dark as its measure
 * among the days', the day picked marked, a day to come none
 * @param {{ days: readonly Day[], value: (did: Did) => number, shades: readonly number[], tip: (day: Day) => ComponentChildren, picked: string | null, onPick: (day: Day) => void, cell: number, today: string }} props
 */
export function Calendar({ days, value, shades, tip, picked, onPick, cell, today }) {
  const weeks = weeksOf(days);
  // The first week starts on a Monday: a column's row is its weekday
  /** @param {number} column @param {number} row */
  const dayAt = (column, row) => weeks[column]?.[row] ?? null;
  return h(HeatGrid, {
    columns: weeks.length,
    names: monthNames(weeks, cell + GAP),
    cell,
    rowNames: true,
    label: `Each day of the last ${weeks.length} weeks, to ${today}`,
    cellAt: (column, row) => {
      const day = dayAt(column, row);
      if (!day) return { shade: null, tip: null };
      return {
        shade: shadeOf(value(day.did), shades),
        tip: tip(day),
        picked: day.key === picked,
      };
    },
    onPick: (column, row) => {
      const day = dayAt(column, row);
      if (day) onPick(day);
    },
  });
}

/**
 * The hours of the week: a column an hour of the day, a cell what was
 * done in it on that weekday, over every week
 * @param {{ week: readonly Did[][], value: (did: Did) => number, tip: (weekday: number, hour: number) => ComponentChildren, cell: number, rowNames: boolean }} props
 */
export function WeekHours({ week, value, tip, cell, rowNames }) {
  const shades = shadesOf(week.flat().map(value));
  return h(HeatGrid, {
    columns: DAY_HOURS,
    names: HOURS_NAMED.map(
      (hour) => /** @type {[number, string]} */ ([hour, String(hour).padStart(2, "0")]),
    ),
    cell,
    rowNames,
    label: "Each hour of each weekday, over every week",
    cellAt: (hour, weekday) => {
      const did = week[weekday]?.[hour];
      return did
        ? { shade: shadeOf(value(did), shades), tip: tip(weekday, hour) }
        : { shade: null, tip: null };
    },
  });
}

/**
 * The size of a cell for the two grids side by side in a width, or one
 * over the other where they would be too small so: the calendar's weeks
 * and the day's hours, each with the weekdays' names
 * @param {number} width
 * @param {number} weeks
 * @returns {{ cell: number, apart: boolean }}
 */
export function cellFor(width, weeks) {
  /** @param {number} columns */
  const room = (columns) => Math.floor((width - ROW_NAMES) / columns) - GAP;
  const side = room(weeks + DAY_HOURS + 2);
  if (side >= LEAST_CELL) return { cell: Math.min(MOST_CELL, side), apart: false };
  const alone = room(Math.max(weeks, DAY_HOURS));
  return { cell: Math.max(SMALLEST_CELL, Math.min(MOST_CELL, alone)), apart: true };
}

/** The legend of the shades, from none to the darkest */
export function ShadesLegend() {
  return h(
    "span",
    { class: "heat-legend", "aria-hidden": "true" },
    h("span", null, "less"),
    [0, 1, 2, 3, 4].map((shade) =>
      h("span", { key: shade, class: cx("heat-legend__cell", `heat--${shade}`) }),
    ),
    h("span", null, "more"),
  );
}
