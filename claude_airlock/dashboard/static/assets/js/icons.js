// The dashboard's icons: line icons on a 24 grid, drawn in the stroke of
// the text around them (currentColor), the size of the text unless told.
// Each is a list of shapes, made as SVG elements, never parsed.

import { s } from "./dom.js";

const P = (d) => ["path", { d }];
const C = (cx, cy, r) => ["circle", { cx, cy, r }];
const R = (x, y, width, height, rx = 2) => ["rect", { x, y, width, height, rx }];

// The copy button's alone: what the dashboard says, it says in words
const ICONS = {
  xCircle: [C(12, 12, 9), P("m15 9-6 6"), P("m9 9 6 6")],
  copy: [R(9, 9, 11, 11, 2), P("M5 15H4.5A1.5 1.5 0 0 1 3 13.5v-9A1.5 1.5 0 0 1 4.5 3h9A1.5 1.5 0 0 1 15 4.5V5")],
  check: [P("M20 6 9 17l-5-5")],
  dot: [C(12, 12, 4)],
};

// An icon, hidden from assistive technology: what it stands for is said in
// text beside it, or by the label of its control.
export function icon(name, className = "icon") {
  const shapes = ICONS[name] || ICONS.dot;
  return s(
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
    shapes.map(([tag, props]) => s(tag, props)),
  );
}
