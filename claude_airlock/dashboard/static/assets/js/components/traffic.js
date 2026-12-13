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
 * When a drawing starts and ends: of the day alone while it is all of one
 * day, with its day once it is not
 * @param {Traffic} traffic
 * @returns {[string, string]}
 */
export function endsOf(traffic) {
  const end = traffic.start + traffic.seconds * traffic.levels.length;
  return [fmt.timeAmong(traffic.start, traffic.start, end), fmt.timeAmong(end, traffic.start, end)];
}

/**
 * What a block of a drawing stands for, said: how long each is, and what
 * the tallest counts
 * @param {Traffic} traffic
 */
export function keyOf(traffic) {
  const most =
    traffic.by === "bytes"
      ? `${fmt.bytes(traffic.most)} sent and received`
      : fmt.plural(traffic.most, "connection");
  if (!traffic.seconds) return `all at one time, ${most}`;
  return `each block is ${fmt.gap(traffic.seconds)}, the tallest ${most}`;
}

/**
 * A drawing said whole, for its title and a screen reader: from when to
 * when, and its key
 * @param {Traffic} traffic
 */
export function scaleOf(traffic) {
  const [from, to] = endsOf(traffic);
  const span = traffic.seconds ? `${from} to ${to}` : from;
  return `${span}: ${keyOf(traffic)}`;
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
 * What was carried to a place over time as a row opens, a narrow screen
 * having no room for the column: the blocks between when they start and
 * end, and under them what a block stands for
 * @param {{ traffic: Traffic }} props
 */
export function TrafficSaid({ traffic }) {
  const [from, to] = endsOf(traffic);
  return h(
    "span",
    { class: "spark-said" },
    h("span", { class: "spark-said__end" }, from),
    h(Sparkline, { traffic }),
    h("span", { class: "spark-said__end" }, traffic.seconds ? to : null),
    h("span", { class: "spark-said__key" }, keyOf(traffic)),
  );
}
