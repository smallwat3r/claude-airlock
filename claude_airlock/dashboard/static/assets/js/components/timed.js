// What the drawings over time do the same way (the timeline of timeline.js,
// the process tree of flame.js and the health board of health.js): a
// pointer over what is drawn says what it is and a click does what it
// leads to, dragging across zooms in on that time and a double click zooms
// out. With the focus on it, the arrow keys go from one thing drawn to the
// next, Enter does what a click does, and Escape lets go of it, then zooms
// out. Each says what it draws, by a key of its own, and what a click on
// it does.

import { h } from "preact";
import { useState } from "preact/hooks";
import { cx, keyStep, stepped } from "../dom.js";
import { placeIn } from "./chart.js";

/** @import { Axis } from "./timeline.js" */

// How far a drag goes before it zooms rather than clicks, in pixels
const LEAST_DRAG = 6;

/**
 * What the reader has done on a drawing so far: the time it is zoomed in
 * on, none for all of it, what is pointed at or stepped to by keys, by its
 * key, and from where to where it is being dragged across, in its pixels
 * @template {string | number} K
 * @typedef {object} Timed
 * @property {[number, number] | null} zoom
 * @property {K | null} chosen
 * @property {{ x0: number, x1: number } | null} drag
 * @property {(zoom: [number, number] | null) => void} setZoom
 * @property {(chosen: K | null) => void} setChosen
 * @property {(drag: { x0: number, x1: number } | null) => void} setDrag
 * @property {(zoom: [number, number]) => void} zoomIn Zoom in on a time,
 *   letting go of what was pointed at
 */

/**
 * What the reader does on a drawing over time, kept as it is drawn: see
 * Timed, and timedEvents for what changes it
 * @template {string | number} K
 * @returns {Timed<K>}
 */
export function useTimed() {
  const [zoom, setZoom] = useState(/** @type {[number, number] | null} */ (null));
  const [chosen, setChosen] = useState(/** @type {K | null} */ (null));
  const [drag, setDrag] = useState(/** @type {{ x0: number, x1: number } | null} */ (null));
  return {
    zoom,
    chosen,
    drag,
    setZoom,
    setChosen,
    setDrag,
    zoomIn(on) {
      setZoom(on);
      setChosen(null);
    },
  };
}

/**
 * What a drawing listens to. pointer goes on what covers its plot, in its
 * svg: left and plotWidth say where the plot is in a drawing so wide. keys
 * go on what holds the focus: stops are the keys they go through, in time
 * order.
 *
 * keyAt says what is at a place of the drawing, none for nothing. activate
 * does what a click on it does and says whether it did anything, left out
 * where a click does nothing. reads: whether the drawing is read all along
 * a drag, what is pointed at then staying so once zoomed in.
 * @template {string | number} K
 * @param {Timed<K>} timed
 * @param {{ axis: Axis, width: number, left: number, plotWidth: number, stops: readonly K[], keyAt: (place: { x: number, y: number }) => K | null, activate?: (key: K) => boolean, reads?: boolean }} drawing
 */
export function timedEvents(timed, drawing) {
  const { zoom, chosen, drag, setZoom, setChosen, setDrag } = timed;
  const { axis, width, left, plotWidth, stops, keyAt, activate, reads = false } = drawing;

  /** @param {PointerEvent} event */
  const placeOf = (event) =>
    placeIn(/** @type {SVGElement} */ (event.currentTarget).ownerSVGElement, event, width);

  return {
    pointer: {
      /** @param {PointerEvent} event */
      onPointerDown(event) {
        if (event.button !== 0) return;
        const { x } = placeOf(event);
        /** @type {Element} */ (event.currentTarget).setPointerCapture(event.pointerId);
        setDrag({ x0: x, x1: x });
      },
      /** @param {PointerEvent} event */
      onPointerMove(event) {
        const place = placeOf(event);
        if (drag) setDrag({ ...drag, x1: Math.max(left, Math.min(left + plotWidth, place.x)) });
        if (!drag || reads) setChosen(keyAt(place));
      },
      // A click is read where it ends, a touch having pointed nothing before
      /** @param {PointerEvent} event */
      onPointerUp(event) {
        if (!drag) return;
        const place = placeOf(event);
        setDrag(null);
        if (Math.abs(place.x - drag.x0) < LEAST_DRAG) {
          const key = keyAt(place);
          if (key !== null) activate?.(key);
          return;
        }
        const from = axis.t(Math.min(place.x, drag.x0));
        const to = axis.t(Math.max(place.x, drag.x0));
        if (to <= from) return;
        if (reads) setZoom([from, to]);
        else timed.zoomIn([from, to]);
      },
      onPointerCancel: () => setDrag(null),
      onPointerLeave: () => drag || setChosen(null),
      onDblClick: () => setZoom(null),
    },
    keys: {
      /** @param {KeyboardEvent} event */
      onKeyDown(event) {
        if (event.key === "Escape") {
          if (chosen !== null) setChosen(null);
          else if (zoom) setZoom(null);
          else return;
          event.preventDefault();
          return;
        }
        if (event.key === "Enter") {
          if (chosen !== null && activate?.(chosen)) event.preventDefault();
          return;
        }
        const step = keyStep(event.key);
        if (step === null || !stops.length) return;
        event.preventDefault();
        const at = chosen === null ? -1 : stops.indexOf(chosen);
        setChosen(stops[stepped(stops.length, at, step)] ?? null);
      },
      onBlur: () => setChosen(null),
    },
  };
}

/**
 * The pauses folded, over a plot so high from its top
 * @param {{ axis: Axis, top?: number, height: number }} props
 */
export const Folds = ({ axis, top = 0, height }) =>
  axis.folds.map((fold) =>
    h("rect", {
      key: fold.x,
      class: "timed__fold",
      x: fold.x,
      y: top,
      width: fold.width,
      height,
    }),
  );

/**
 * The time being dragged across, over a plot so high
 * @param {{ drag: { x0: number, x1: number } | null, height: number }} props
 */
export const Dragged = ({ drag, height }) =>
  drag
    ? h("rect", {
        class: "timed__drag",
        x: Math.min(drag.x0, drag.x1),
        y: 0,
        width: Math.abs(drag.x1 - drag.x0),
        height,
      })
    : null;

/**
 * The end of a drawing that runs on, over a plot so high from its top: now,
 * none of one that does not or that is zoomed in on what was before
 * @param {{ axis: Axis, at: number | null, top?: number, height: number }} props
 */
export const NowLine = ({ axis, at, top = 0, height }) =>
  at !== null && at <= axis.to
    ? h("line", {
        class: "timed__now",
        x1: axis.x(at),
        x2: axis.x(at),
        y1: top,
        y2: top + height,
      })
    : null;

/**
 * What zooms a drawing out, none where it is not zoomed in
 * @param {{ timed: Pick<Timed<never>, "zoom" | "setZoom"> }} props
 */
export const ZoomOut = ({ timed }) =>
  timed.zoom
    ? h(
        "button",
        {
          type: "button",
          class: "btn btn--sm",
          onClick: () => timed.setZoom(null),
          title: "Show all of it again (Escape)",
        },
        "zoom out",
      )
    : null;

/**
 * What is said of something pointed at, for its tooltip: its title, in red
 * where it went wrong, and its rows, a row without a name a line of its own
 * @typedef {{ title: string, wrong?: boolean, rows: [string, string][] }} Said
 */

/** @param {{ said: Said }} props */
export const TipSaid = ({ said }) => [
  h("div", { class: cx("tooltip__title", said.wrong && "text-critical") }, said.title),
  said.rows.map(([name, value], place) =>
    h(
      "div",
      { key: place, class: cx("timed__tip-row", !name && "timed__tip-row--line") },
      name ? h("span", { class: "tooltip__name" }, name) : null,
      h("span", { class: "tooltip__value" }, value),
    ),
  ),
];
