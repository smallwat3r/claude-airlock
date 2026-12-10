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

// The copy button's, and the chevron of a row that opens (see
// RowToggle): what the dashboard says, it says in words
const SHAPES = {
  chevron: () => [P("m9 5 7 7-7 7")],
  xCircle: () => [C(12, 12, 9), P("m15 9-6 6"), P("m9 9 6 6")],
  copy: () => [
    R(9, 9, 11, 11, 2),
    P("M5 15H4.5A1.5 1.5 0 0 1 3 13.5v-9A1.5 1.5 0 0 1 4.5 3h9A1.5 1.5 0 0 1 15 4.5V5"),
  ],
  check: () => [P("M20 6 9 17l-5-5")],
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
