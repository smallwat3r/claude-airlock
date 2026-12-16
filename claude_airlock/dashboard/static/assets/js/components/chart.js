// Charts of a session's health over time: one measure each, on one axis,
// with its limit drawn as a line where it has one. A crosshair follows the
// pointer or the arrow keys and a tooltip says the values; the same data
// is one click away as a table. Of a session that runs, followed, the time
// runs on to now past the latest sample, as the timeline does.

import { h } from "preact";
import { useEffect, useId, useMemo, useRef, useState } from "preact/hooks";
import { useRunTo } from "../clock.js";
import { cx, keyStep, stepped } from "../dom.js";
import * as fmt from "../format.js";
import { useWidth } from "../hooks.js";
import { useHeldPages } from "./pager.js";
import { wrongRow } from "./table.js";
import { Tag } from "./ui.js";

/** @import { ComponentChildren } from "preact" */
/** @import { HealthPoint } from "../types" */
/** @import { Gravity } from "./table.js" */
/** @import { Tone } from "./ui.js" */

/**
 * An item of a ranked list: its name, its figure, what it says on a
 * pointer over it, and how it went wrong where it did, with a word of it
 * @typedef {{ name: string, value: number, title?: string, wrong?: { gravity: Gravity, tag: string } }} RankedItem
 */

const MARGIN = { top: 8, right: 8, bottom: 18, left: 44 };
const HEIGHT = 136;
// The latest samples the table of a chart lists
const TABLE_ROWS = 200;
// The width a chart is drawn at before it is measured, as when it is
// shown again from its table
const FIRST_WIDTH = 600;
// Past this share of the width of a drawing, its tooltip opens to the
// left of what it says
const FLIP_AT = 0.6;

/**
 * Round steps for an axis, so its ticks read as numbers people use
 * @param {number} span
 * @param {number} ticks
 */
function niceStep(span, ticks) {
  const raw = span / Math.max(1, ticks);
  const power = 10 ** Math.floor(Math.log10(raw));
  const fraction = raw / power;
  const nice =
    fraction <= 1 ? 1 : fraction <= 2 ? 2 : fraction <= 2.5 ? 2.5 : fraction <= 5 ? 5 : 10;
  return nice * power;
}

/**
 * unit: what a tick is a round number of (a GiB for memory), 1 for none
 * @param {number} top
 * @param {number} [ticks]
 * @param {number} [unit]
 */
export function niceTicks(top, ticks = 4, unit = 1) {
  if (!(top > 0)) return [0, unit];
  const step = niceStep(top / unit, ticks) * unit;
  const values = [];
  for (let at = 0; at <= top + step * 0.001; at += step) values.push(at);
  const last = values.at(-1) ?? 0;
  if (last < top) values.push(last + step);
  return values;
}

/** @typedef {{ name: string, values: readonly [number, number | null][] }} Series */

/**
 * A moment marked across a chart: when, its kind, which its colour is
 * of, and what the tooltip says of it
 * @typedef {{ t: number, kind: string, label: string }} Mark
 */

/**
 * A kind of mark as the legend names it, and a few of them as the
 * tooltip of a time says them
 * @typedef {{ kind: string, label: string }} MarkKind
 */

// The most marks the tooltip of a time says, the others counted
const MARKS_TOLD = 4;
/** @type {readonly never[]} */
const NO_MARKS = [];

/**
 * What a chart draws: the series with a value, every time any has one,
 * the value of each at each, and the ticks of its axis up to the limit
 * where it is above every value
 * @param {readonly Series[]} series
 * @param {number | undefined} limit
 * @param {((top: number) => number) | undefined} unit
 */
function measure(series, limit, unit) {
  const shown = series.filter((one) => one.values.some(([, v]) => fmt.isNumber(v)));
  if (!shown.length) return null;
  const times = Array.from(new Set(shown.flatMap((one) => one.values.map(([t]) => t)))).sort(
    (a, b) => a - b,
  );
  const valueAt = shown.map(
    (one) =>
      new Map(
        one.values.filter(
          /** @returns {pair is [number, number]} */ (pair) => fmt.isNumber(pair[1]),
        ),
      ),
  );
  const top = Math.max(
    fmt.isNumber(limit) ? limit : 0,
    ...shown.flatMap((one) => one.values.map(([, v]) => (fmt.isNumber(v) ? v : 0))),
  );
  const ticks = niceTicks(top, 4, unit ? unit(top) : 1);
  return { shown, times, valueAt, ticks, yMax: ticks.at(-1) || 1, limit };
}

/** @typedef {NonNullable<ReturnType<typeof measure>>} Measured */

/**
 * The swatch of a series, of the limit, or of a kind of mark, of the
 * family of swatches its drawing has
 * @param {{ which: number | string, family?: string }} props
 */
export const Swatch = ({ which, family = "legend-swatch" }) =>
  h("span", { class: cx(family, `${family}--${which}`), "aria-hidden": "true" });

/**
 * An item of a legend: its swatch and what it names
 * @param {{ which: number | string, label: string, family?: string }} props
 */
export const LegendItem = ({ which, label, family }) =>
  h("span", { class: "legend-item" }, h(Swatch, { which, family }), label);

/**
 * The tooltip of a drawing, beside the place x of it, to its left past
 * FLIP_AT of its width, at top where given. Hidden where x is none.
 * @param {{ x: number | null, width: number, top?: number, className?: string, children?: ComponentChildren }} props
 */
export function Tooltip({ x, width, top, className, children }) {
  return h(
    "div",
    {
      class: cx("tooltip", className, x !== null && x > width * FLIP_AT && "tooltip--left"),
      role: "status",
      "aria-live": "polite",
      hidden: x === null,
      style:
        x === null
          ? undefined
          : { "--tip-x": `${x}px`, ...(top === undefined ? {} : { top: `${top}px` }) },
    },
    x === null ? null : children,
  );
}

/**
 * Where a pointer is on a drawing of one width, in the drawing's own
 * units however wide it is shown
 * @param {SVGSVGElement | null} svg
 * @param {{ clientX: number, clientY: number }} event
 * @param {number} width
 */
export function placeIn(svg, event, width) {
  const box = svg?.getBoundingClientRect();
  if (!box) return { x: 0, y: 0 };
  const scale = width / (box.width || width);
  return { x: (event.clientX - box.left) * scale, y: (event.clientY - box.top) * scale };
}

/**
 * The path of a line through points, each [t, v] drawn at x(t), y(v)
 * @param {readonly (readonly [number, number])[]} points
 * @param {(t: number) => number} x
 * @param {(v: number) => number} y
 */
export const linePath = (points, x, y) =>
  points
    .map(([t, v], place) => `${place ? "L" : "M"}${x(t).toFixed(1)},${y(v).toFixed(1)}`)
    .join("");

/**
 * The path of the area under a line through points, down to its foot:
 * none for fewer than two
 * @param {readonly (readonly [number, number])[]} points
 * @param {(t: number) => number} x
 * @param {(v: number) => number} y
 * @param {number} foot
 */
export function areaPath(points, x, y, foot) {
  const first = points[0];
  const last = points.at(-1);
  if (!first || !last || points.length < 2) return "";
  return `${linePath(points, x, y)}L${x(last[0]).toFixed(1)},${foot}L${x(first[0]).toFixed(1)},${foot}Z`;
}

/**
 * The values of a chart as a table, the latest first
 * @param {{ title: string, data: Measured, format: (value: number | undefined) => string }} props
 */
function ChartTable({ title, data, format }) {
  const { shown, times, valueAt } = data;
  const rows = times.slice(-TABLE_ROWS).reverse();
  return h(
    "div",
    { class: "table-wrap chart__table" },
    h(
      "table",
      { class: "table table--compact" },
      h("caption", { class: "visually-hidden" }, `${title}, the latest ${rows.length} samples`),
      h(
        "thead",
        null,
        h(
          "tr",
          null,
          h("th", { scope: "col" }, "time"),
          shown.map((one) => h("th", { scope: "col", class: "num" }, one.name)),
        ),
      ),
      h(
        "tbody",
        null,
        rows.map((t) =>
          h(
            "tr",
            { key: t },
            h("td", { class: "num" }, fmt.timeAmong(t, times[0] ?? t, times.at(-1) ?? t)),
            valueAt.map((values) => h("td", { class: "num" }, format(values.get(t)))),
          ),
        ),
      ),
    ),
  );
}

/**
 * The marks the tooltip of a time says: those since the time before it,
 * of the first time those up to it
 * @param {readonly Mark[]} marks
 * @param {readonly number[]} times
 * @param {number} index
 */
export function marksAt(marks, times, index) {
  const at = times[index];
  if (at === undefined) return [];
  const before = index > 0 ? (times[index - 1] ?? -Infinity) : -Infinity;
  return marks.filter((mark) => mark.t > before && mark.t <= at);
}

/**
 * The plot of a chart, its crosshair on the time pointed, null for none.
 * runsOn: whether its time runs on to now (see useRunTo)
 * @param {{ title: string, data: Measured, width: number, limitLabel: string, format: (value: number | undefined) => string, pointed: number | null, point: (time: number | null) => void, marks: readonly Mark[], runsOn: boolean }} props
 */
function Plot({ title, data, width, limitLabel, format, pointed, point, marks, runsOn }) {
  const { shown, times, valueAt, ticks, yMax, limit } = data;
  const plotWidth = Math.max(10, width - MARGIN.left - MARGIN.right);
  const plotHeight = HEIGHT - MARGIN.top - MARGIN.bottom;
  // How many seconds a pixel is, as the axis last drawn had it
  const perPixel = useRef(1);
  const until = useRunTo(runsOn, perPixel);
  const first = times[0] ?? 0;
  const last = Math.max(times.at(-1) ?? first, until ?? -Infinity);
  const span = last - first || 1;
  perPixel.current = span / plotWidth;
  /** @param {number} t */
  const x = (t) => MARGIN.left + ((t - first) / span) * plotWidth;
  /** @param {number} v */
  const y = (v) => MARGIN.top + plotHeight - (v / yMax) * plotHeight;
  const svg = useRef(/** @type {SVGSVGElement | null} */ (null));

  // The crosshair stays on the time it was on, or the nearest after
  const found = pointed === null ? -1 : times.findIndex((t) => t >= pointed);
  const index = pointed === null ? -1 : found < 0 ? times.length - 1 : found;
  const at = times[index];

  /** @param {PointerEvent} event */
  const nearest = (event) => {
    const t = first + ((placeIn(svg.current, event, width).x - MARGIN.left) / plotWidth) * span;
    let best = first;
    for (const one of times) if (Math.abs(one - t) < Math.abs(best - t)) best = one;
    return best;
  };

  const latest = shown.map((one) => {
    const values = one.values.filter(([, v]) => fmt.isNumber(v));
    return `${one.name} latest ${format(values.at(-1)?.[1] ?? undefined)}`;
  });
  const points = shown.map((one) =>
    one.values.filter(/** @returns {pair is [number, number]} */ (pair) => fmt.isNumber(pair[1])),
  );
  const labels = span > 1 ? [first, first + span / 2, last] : [first];
  const drawn = marks.filter((mark) => mark.t >= first && mark.t <= last);
  const told = index < 0 ? [] : marksAt(marks, times, index);

  return [
    h(
      "svg",
      {
        ref: svg,
        class: "chart__svg",
        viewBox: `0 0 ${width} ${HEIGHT}`,
        width,
        height: HEIGHT,
        role: "img",
        "aria-label": `${title}: ${latest.join(", ")}${fmt.isNumber(limit) ? `, ${limitLabel} ${format(limit)}` : ""}`,
      },
      ticks.map((tick) => [
        h("line", {
          class: "chart__grid",
          x1: MARGIN.left,
          x2: MARGIN.left + plotWidth,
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
            "dominant-baseline": "middle",
          },
          format(tick),
        ),
      ]),
      h("line", {
        class: "chart__axis",
        x1: MARGIN.left,
        x2: MARGIN.left + plotWidth,
        y1: y(0),
        y2: y(0),
      }),
      labels.map((t, place) =>
        h(
          "text",
          {
            class: "chart__tick",
            x: x(t),
            y: HEIGHT - 4,
            "text-anchor": place === 0 ? "start" : place === labels.length - 1 ? "end" : "middle",
          },
          fmt.timeAmong(t, first, last),
        ),
      ),
      drawn.map((mark) =>
        h("line", {
          class: cx("chart__mark", `chart__mark--${mark.kind}`),
          x1: x(mark.t),
          x2: x(mark.t),
          y1: MARGIN.top,
          y2: MARGIN.top + plotHeight,
        }),
      ),
      fmt.isNumber(limit)
        ? h("line", {
            class: "chart__limit",
            x1: MARGIN.left,
            x2: MARGIN.left + plotWidth,
            y1: y(limit),
            y2: y(limit),
          })
        : null,
      points.map((line, which) => {
        const end = line.at(-1);
        return [
          which === 0 && shown.length === 1
            ? h("path", { class: "chart__area", d: areaPath(line, x, y, y(0)) })
            : null,
          h("path", {
            class: cx("chart__line", `chart__line--${which + 1}`),
            d: linePath(line, x, y),
          }),
          end
            ? h("circle", {
                class: cx("chart__end", `chart__end--${which + 1}`),
                cx: x(end[0]),
                cy: y(end[1]),
                r: 3,
              })
            : null,
        ];
      }),
      h(
        "g",
        { class: "chart__cross", visibility: at === undefined ? "hidden" : "visible" },
        h("line", {
          class: "chart__crossline",
          x1: at === undefined ? undefined : x(at),
          x2: at === undefined ? undefined : x(at),
          y1: MARGIN.top,
          y2: MARGIN.top + plotHeight,
        }),
        shown.map((_, which) => {
          const v = at === undefined ? undefined : valueAt[which]?.get(at);
          return h("circle", {
            class: cx("chart__dot", `chart__dot--${which + 1}`),
            r: 4,
            visibility: fmt.isNumber(v) ? "visible" : "hidden",
            cx: fmt.isNumber(v) && at !== undefined ? x(at) : undefined,
            cy: fmt.isNumber(v) ? y(v) : undefined,
          });
        }),
      ),
      h("rect", {
        class: "chart__hit",
        x: MARGIN.left,
        y: MARGIN.top,
        width: plotWidth,
        height: plotHeight,
        onPointerMove: (/** @type {PointerEvent} */ event) => point(nearest(event)),
        onPointerLeave: () => point(null),
      }),
    ),
    h(
      Tooltip,
      { x: at === undefined ? null : x(at), width },
      at === undefined
        ? null
        : [
            h("div", { class: "tooltip__title" }, fmt.timeAmong(at, first, last)),
            shown.map((one, which) =>
              h(
                "div",
                { class: "tooltip__row" },
                h(Swatch, { which: which + 1 }),
                h("span", { class: "tooltip__name" }, one.name),
                h("span", { class: "tooltip__value" }, format(valueAt[which]?.get(at))),
              ),
            ),
            fmt.isNumber(limit)
              ? h(
                  "div",
                  { class: "tooltip__row tooltip__row--muted" },
                  h(Swatch, { which: "limit" }),
                  h("span", { class: "tooltip__name" }, limitLabel),
                  h("span", { class: "tooltip__value" }, format(limit)),
                )
              : null,
            told
              .slice(0, MARKS_TOLD)
              .map((mark) =>
                h(
                  "div",
                  { class: "tooltip__row" },
                  h(Swatch, { which: mark.kind }),
                  h("span", { class: "tooltip__name" }, mark.label),
                ),
              ),
            told.length > MARKS_TOLD
              ? h(
                  "div",
                  { class: "tooltip__row tooltip__row--muted" },
                  `${fmt.count(told.length - MARKS_TOLD)} more`,
                )
              : null,
          ],
    ),
  ];
}

/**
 * A line chart of one measure. series: up to three, coloured in the fixed
 * order; limit: a value drawn as a dashed line and named; format: how a
 * value of the measure is written; marks: moments drawn across it, which
 * the tooltip of the time after each says, and markKinds those the legend
 * names; runsOn: whether its time runs on to now past its latest value,
 * of a session that runs. What the reader chose (the table, the sample
 * the crosshair is on) and the focus stay as new samples come.
 * @param {{ title: string, series: readonly Series[], limit?: number, limitLabel?: string, format?: (value: number | undefined) => string, empty?: string, unit?: (top: number) => number, marks?: readonly Mark[], markKinds?: readonly MarkKind[], runsOn?: boolean }} props
 */
export function LineChart({
  title,
  series,
  limit,
  limitLabel = "limit",
  format = fmt.count,
  empty = "no samples yet",
  unit,
  marks = NO_MARKS,
  markKinds = NO_MARKS,
  runsOn = false,
}) {
  const id = useId();
  const body = useRef(/** @type {HTMLDivElement | null} */ (null));
  const [asTable, setAsTable] = useState(false);
  const width = useWidth(body);
  const [pointed, setPointed] = useState(/** @type {number | null} */ (null));
  const data = useMemo(() => measure(series, limit, unit), [series, limit, unit]);

  useEffect(() => {
    if (!data) setPointed(null);
  }, [data]);

  /** @param {KeyboardEvent} event */
  const onKeyDown = (event) => {
    if (!data) return;
    const { times } = data;
    if (event.key === "Escape") {
      setPointed(null);
      return;
    }
    const step = keyStep(event.key);
    if (step === null) return;
    event.preventDefault();
    const found = pointed === null ? -1 : times.findIndex((t) => t >= pointed);
    const index = pointed === null ? -1 : found < 0 ? times.length - 1 : found;
    // From none, either arrow goes to the latest: from past it
    setPointed(times[stepped(times.length, index < 0 ? times.length : index, step)] ?? null);
  };

  const legend = [
    data && data.shown.length > 1
      ? data.shown.map((one, at) => h(LegendItem, { which: at + 1, label: one.name }))
      : null,
    data && fmt.isNumber(data.limit)
      ? h(LegendItem, { which: "limit", label: `${limitLabel} ${format(data.limit)}` })
      : null,
    data
      ? markKinds
          .filter(({ kind }) => marks.some((mark) => mark.kind === kind))
          .map(({ kind, label }) => h(LegendItem, { which: kind, label }))
      : null,
  ];

  return h(
    "figure",
    { class: "chart", "aria-labelledby": `${id}-title` },
    h(
      "figcaption",
      { class: "chart__head" },
      h("span", { class: "chart__title", id: `${id}-title` }, title),
      h("div", { class: "chart__legend" }, legend),
      h(
        "button",
        {
          class: "btn btn--sm",
          type: "button",
          disabled: !data,
          "aria-pressed": String(asTable),
          "aria-label": `${title}: show as ${asTable ? "a chart" : "a table"}`,
          title: asTable ? "Show the values as a chart" : "Show the values as a table",
          onClick: () => setAsTable(!asTable),
        },
        asTable ? "chart" : "table",
      ),
    ),
    h(
      "div",
      { ref: body, class: "chart__body" },
      !data
        ? h("div", { class: "chart__empty" }, empty)
        : asTable
          ? h(ChartTable, { title, data, format })
          : h(
              "div",
              {
                class: "chart__plot",
                tabIndex: 0,
                "aria-label": `${title}, use the arrow keys to read the values`,
                onKeyDown,
                onBlur: () => setPointed(null),
              },
              h(Plot, {
                title,
                data,
                width: width || FIRST_WIDTH,
                limitLabel,
                format,
                pointed,
                point: setPointed,
                marks,
                runsOn,
              }),
            ),
    ),
  );
}

/**
 * What picks an item of RankedBars by its name: the name picked, none for
 * none, what a name's button says it does, what is told of a click, and
 * whether a name can be picked, every one where it does not say
 * @typedef {object} Picking
 * @property {string | null} picked
 * @property {(name: string) => string} title
 * @property {(name: string) => void} onPick
 * @property {(name: string) => boolean} [can]
 */

/**
 * The largest of a list, a line each: its name, a bar of its share of the
 * largest, and its figure, as a terminal histogram draws them. Past most,
 * the rest come on a click of the line that counts them, a page at a time
 * (see useHeldPages), and go again on another. open: whether they are
 * shown at first, onOpen(open) told of a
 * click, for a list drawn again to keep them as they were. paged: most
 * a page from the first instead, with the pages to turn under them, the
 * last as long as the others for its buttons to stay where they are, of
 * a list in a box beside others, as high as they are: nothing to open
 * then, open and onOpen do nothing. all: how many
 * there are, of a list given cut, those past it said at its end. An item
 * that went wrong is marked as a row of a table is, with a tag that says
 * how. With picking, each name is a button that picks its item, the one
 * picked pressed, see Picking. columns: the lines side by side, as many
 * as fit, for a list as wide as the page. Each figure has the room of the
 * widest of the whole list, for every bar to be as long as the others,
 * side by side and from one page to the next.
 * @param {{ items: readonly RankedItem[], format?: (value: number) => string, label: string, most?: number, tone?: Tone, open?: boolean, onOpen?: (open: boolean) => void, paged?: boolean, all?: number, picking?: Picking, columns?: boolean }} props
 */
export function RankedBars({
  items,
  format = fmt.count,
  label,
  most = 8,
  tone,
  open: opened = false,
  onOpen,
  paged = false,
  all = items.length,
  picking,
  columns = false,
}) {
  const [open, setOpen] = useState(opened);
  const pages = useHeldPages(items.length, paged ? most : undefined, label);
  const toggle = useRef(/** @type {HTMLButtonElement | null} */ (null));
  const folded = useRef(false);
  useEffect(() => {
    // Folded, the button comes up the page: kept in view
    if (folded.current) toggle.current?.scrollIntoView({ block: "nearest" });
    folded.current = false;
  }, [open]);

  // Of the whole list, for a bar not to change as the rest come
  const top = Math.max(1, ...items.map((item) => item.value));
  // In characters, the figures being in the monospace face of data
  const widest = Math.max(0, ...items.map((item) => format(item.value).length));
  const unlisted = all - items.length;
  const note = unlisted > 0 ? h("span", null, `${fmt.count(unlisted)} not listed`) : null;
  const cut = items.length > most;
  const shown = !cut
    ? items
    : open || paged
      ? items.slice(pages.from, pages.from + pages.most)
      : items.slice(0, most);
  const blank = cut && paged ? most - shown.length : 0;
  return h(
    "ol",
    {
      class: cx("ranked", columns && "ranked--columns"),
      style: { "--ranked-figure": `${widest}ch` },
      "aria-label": label,
      ref: pages.list,
      "data-paged": "",
    },
    shown.map((item) =>
      h(
        "li",
        {
          key: item.name,
          class: cx("ranked__item", wrongRow(item.wrong?.gravity ?? null)),
          title: item.title || item.name,
        },
        item.wrong
          ? h(
              "span",
              { class: "ranked__name cell-line" },
              h("span", { class: "cell-name" }, item.name),
              h(Tag, { tone: item.wrong.gravity }, item.wrong.tag),
            )
          : picking && (picking.can?.(item.name) ?? true)
            ? h(
                "button",
                {
                  type: "button",
                  class: "ranked__name ranked__pick",
                  "aria-pressed": String(picking.picked === item.name),
                  title: picking.title(item.name),
                  onClick: () => picking.onPick(item.name),
                },
                item.name,
              )
            : h("span", { class: "ranked__name" }, item.name),
        h("span", {
          class: cx("ranked__track", tone && `ranked__track--${tone}`),
          style: { "--share": String(item.value / top) },
          "aria-hidden": "true",
        }),
        h("span", { class: "ranked__value" }, format(item.value)),
      ),
    ),
    // The lines a last page lacks, as a line is but not shown, for its
    // pages to turn to to stay where they are, keyed by number apart from
    // the items' names
    Array.from({ length: blank }, (_, at) =>
      h(
        "li",
        { key: at, class: "ranked__item ranked__item--blank", "aria-hidden": "true" },
        h("span", { class: "ranked__name" }, "\u00a0"),
        h("span", { class: "ranked__track" }),
        h("span", { class: "ranked__value" }, "\u00a0"),
      ),
    ),
    cut || note
      ? h(
          "li",
          { key: "more", class: "ranked__more" },
          cut && !paged
            ? h(
                "button",
                {
                  ref: toggle,
                  class: "btn btn--sm",
                  type: "button",
                  "aria-expanded": String(open),
                  onClick: () => {
                    folded.current = open;
                    setOpen(!open);
                    pages.reset();
                    if (onOpen) onOpen(!open);
                  },
                },
                open ? "fewer" : `+${fmt.count(items.length - most)} more`,
              )
            : null,
          note,
          cut && (open || paged) ? pages.pager : null,
        )
      : null,
  );
}

/**
 * Memory is read in the binary units its limits are set in
 * @param {number} top
 */
const memoryUnit = (top) => (top >= 2 ** 30 ? 2 ** 30 : top >= 2 ** 20 ? 2 ** 20 : 1);

/** @param {number | undefined} value */
const percent = (value) => fmt.percent(value);

/**
 * The latest number a sample has of a measure
 * @param {readonly HealthPoint[]} points
 * @param {keyof HealthPoint} name
 */
function latestOf(points, name) {
  return points
    .map((point) => point[name])
    .filter(fmt.isNumber)
    .at(-1);
}

// The most of the time a sandbox can have waited for memory, in percent
const ALL_THE_TIME = 100;

/**
 * The health of a session, as charts: memory, CPU and processes, each
 * against its limit, and once it waited for memory, for how much of the
 * time it did, which comes before it runs out. empty: what each says
 * without any sample. runsOn: whether their time runs on to now, of a
 * session that runs, see LineChart.
 * @param {{ points: readonly HealthPoint[], empty?: string, runsOn?: boolean }} props
 */
export function HealthBoard({ points, empty, runsOn = false }) {
  const charts = useMemo(() => {
    const cpus = latestOf(points, "cpus");
    /**
     * @param {string} name
     * @param {(point: HealthPoint) => number | null} value
     * @returns {Series[]}
     */
    const series = (name, value) => [
      { name, values: points.map((point) => [point.t, value(point)]) },
    ];
    return {
      memory: series("used", (point) => point.memory),
      memoryLimit: latestOf(points, "memory_limit"),
      cpu: series("cpu", (point) => point.cpu),
      quota: fmt.isNumber(cpus) ? cpus * 100 : undefined,
      pids: series("processes", (point) => point.pids),
      pidsLimit: latestOf(points, "pids_limit"),
      // Shown once the sandbox waited for memory at all
      stalled: points.some((point) => (point.stalled ?? 0) > 0)
        ? series("waited", (point) => point.stalled)
        : null,
    };
  }, [points]);
  return h(
    "div",
    { class: "chart-grid" },
    h(LineChart, {
      title: "memory",
      series: charts.memory,
      limit: charts.memoryLimit,
      format: fmt.memory,
      unit: memoryUnit,
      empty,
      runsOn,
    }),
    h(LineChart, {
      title: "cpu",
      series: charts.cpu,
      limit: charts.quota,
      limitLabel: "quota",
      format: percent,
      empty,
      runsOn,
    }),
    h(LineChart, {
      title: "processes",
      series: charts.pids,
      limit: charts.pidsLimit,
      format: fmt.count,
      empty,
      runsOn,
    }),
    charts.stalled
      ? h(LineChart, {
          title: "waiting for memory",
          series: charts.stalled,
          limit: ALL_THE_TIME,
          limitLabel: "all the time",
          format: percent,
          empty,
          runsOn,
        })
      : null,
  );
}
