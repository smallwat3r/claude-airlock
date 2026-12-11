// What was carried to a place over time, as a line of blocks: the server
// shares it among buckets of the same length and says how high each is
// (see Traffic of destinations.py), the page draws each as a block of
// that height, and says the scale in the title and to a screen reader.

import { h } from "preact";
import * as fmt from "../format.js";

/** @import { Traffic } from "../types" */

// A block for each level, none for nothing carried: the server draws no
// bucket where something was carried at none
const BLOCKS = " ▁▂▃▄▅▆▇█";

/**
 * The blocks of a drawing, one for each bucket
 * @param {readonly number[]} levels
 */
export const blocksOf = (levels) =>
  levels.map((level) => BLOCKS[Math.min(Math.max(level, 0), BLOCKS.length - 1)] ?? " ").join("");

/**
 * What a drawing's scale is, said: the most carried in one bucket and how
 * long a bucket is
 * @param {Traffic} traffic
 */
export function scaleOf(traffic) {
  const most =
    traffic.by === "bytes" ? fmt.bytes(traffic.most) : fmt.plural(traffic.most, "connection");
  if (!traffic.seconds) return `all at one time: ${most}`;
  return `over time, a bucket is ${fmt.gap(traffic.seconds)}, the most in one ${most}`;
}

/**
 * What was carried to a place over time, none where it is not drawn (a
 * trace read before it was)
 * @param {{ traffic: Traffic | null | undefined }} props
 */
export function Sparkline({ traffic }) {
  if (!traffic) return h("span", { class: "text-quiet" }, fmt.NONE);
  const said = scaleOf(traffic);
  return h(
    "span",
    {
      class: "spark",
      role: "img",
      title: said,
      "aria-label": said,
      // As wide as its blocks in the data face: a face without them
      // draws them in another, which a table does not measure its
      // column by
      style: { width: `${traffic.levels.length}ch` },
    },
    blocksOf(traffic.levels),
  );
}

/**
 * What was carried to a place over time with its scale beside it, as a
 * row opens: a narrow screen has no room for the column
 * @param {{ traffic: Traffic }} props
 */
export function TrafficSaid({ traffic }) {
  return h(
    "span",
    { class: "spark-said" },
    h(Sparkline, { traffic }),
    h("span", { class: "text-quiet" }, scaleOf(traffic)),
  );
}
