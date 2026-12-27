// The dashboard's icons: line icons on a 24 grid, drawn in the stroke of
// the text around them (currentColor), the size of the text unless told.
// Each is a list of shapes, made as SVG elements, never parsed.

import { h } from "preact";

/** @import { VNode } from "preact" */

/** @param {string} d */
const P = (d) => h("path", { d });
/**
 * @param {number} cx
 * @param {number} cy
 * @param {number} r
 */
const C = (cx, cy, r) => h("circle", { cx, cy, r });
/**
 * @param {number} x
 * @param {number} y
 * @param {number} width
 * @param {number} height
 * @param {number} rx
 */
const R = (x, y, width, height, rx) => h("rect", { x, y, width, height, rx });

// The copy button's, the chevron of what opens (see RowToggle, EventRow
// and the notes of the overview) and the arrows of a terminal's keys: what
// the dashboard says, it says in words. Each is centred on the grid, the
// chevron for it to stay where it is as it is turned.
const SHAPES = {
  chevron: () => [P("m8.5 5 7 7-7 7")],
  xCircle: () => [C(12, 12, 9), P("m15 9-6 6"), P("m9 9 6 6")],
  copy: () => [
    R(9.5, 9.5, 11, 11, 2),
    P("M5.5 15.5H5A1.5 1.5 0 0 1 3.5 14V5A1.5 1.5 0 0 1 5 3.5h9A1.5 1.5 0 0 1 15.5 5v.5"),
  ],
  check: () => [P("M20 6 9 17l-5-5")],
  arrowLeft: () => [P("M19 12H5"), P("m11 6-6 6 6 6")],
  arrowUp: () => [P("M12 19V5"), P("m6 11 6-6 6 6")],
  arrowDown: () => [P("M12 5v14"), P("m6 13 6 6 6-6")],
  arrowRight: () => [P("M5 12h14"), P("m13 6 6 6-6 6")],
};

/** @typedef {keyof typeof SHAPES} IconName */

/**
 * An icon, hidden from assistive technology: what it stands for is said
 * in text beside it, or by the label of its control
 * @param {{ name: IconName, className?: string }} props
 * @returns {VNode}
 */
export function Icon({ name, className = "icon" }) {
  return h(
    "svg",
    {
      class: className,
      viewBox: "0 0 24 24",
      fill: "none",
      stroke: "currentColor",
      "stroke-width": "1.75",
      "stroke-linecap": "round",
      "stroke-linejoin": "round",
      "aria-hidden": "true",
      focusable: "false",
    },
    SHAPES[name](),
  );
}
