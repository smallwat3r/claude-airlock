// Where the sessions' traffic went: a flow from each project on the left
// to each host on the right, each band as thick as what went between
// them, by the bytes both ways or by the connections, the share of its
// connections that failed or were denied in red at its foot. Past the
// most of a side the rest are one node that counts them, the hosts where
// something went wrong kept first among those shown. A pointer over a
// band or a node says what it carried, and a click on a node picks it,
// as the page that draws it says.

import { h } from "preact";
import { useId, useMemo, useRef, useState } from "preact/hooks";
import { cx, keep, kept } from "../dom.js";
import * as fmt from "../format.js";
import { useWidth } from "../hooks.js";
import { LegendItem, Tooltip } from "./chart.js";

/** @import { Flowed, FlowHost, FlowProject, Flows } from "../types" */

/**
 * What the bands are as thick as: the bytes both ways, or the
 * connections
 * @typedef {"bytes" | "connections"} FlowBy
 */

/**
 * A node of a side: a project or a host, or the others of its side summed
 * as one (more counts them), with what it carried, by the measure and in
 * all, and of a project the colour of its bands, 1 to COLOURS, 0 for
 * none. Of the others the sessions are not known (-1): a session can be
 * of several of them. Where it is drawn: the top of its bar and its
 * height, and the middle of its label, with what the label says of its
 * name and of its value.
 * @typedef {object} FlowNode
 * @property {string} key
 * @property {"project" | "host"} side
 * @property {string} name
 * @property {number} more
 * @property {FlowProject | FlowHost | null} of
 * @property {Flowed} flowed
 * @property {number} value
 * @property {number} colour
 * @property {number} x
 * @property {number} y
 * @property {number} height
 * @property {number} middle
 * @property {string} label
 * @property {string} said
 */

/**
 * A band from a node of the left to one of the right: what went between
 * them, how thick it is drawn and how much of that is red, where it
 * leaves and reaches its nodes, and its paths
 * @typedef {object} FlowBand
 * @property {string} key
 * @property {FlowNode} from
 * @property {FlowNode} to
 * @property {Flowed} flowed
 * @property {number} value
 * @property {number} width
 * @property {number} wrong
 * @property {number} y0
 * @property {number} y1
 * @property {string} path
 * @property {string} wrongPath
 */

/**
 * What the drawing is: its size, its sides and its bands, by what
 * @typedef {{ width: number, height: number, left: FlowNode[], right: FlowNode[], bands: FlowBand[], by: FlowBy }} FlowLayout
 */

// How it is laid out: the width of a node's bar, the least height of a
// node, a line of its label, and the gap between two, the room between a
// bar and its label, the width of a letter of a label, the least and the
// most height of the bands of a side and the height a node adds to the
// least, the least width of a band and of one where something went
// wrong, of the red of one, and the room above and below the nodes
export const SHAPE = Object.freeze({
  bar: 6,
  row: 18,
  gap: 6,
  pad: 6,
  letter: 6.8,
  leastSpan: 36,
  mostSpan: 280,
  perNode: 28,
  leastBand: 1,
  leastWrong: 3,
  leastRed: 1.5,
  room: 6,
});
// The most hosts and projects shown, the node of the others among them,
// and of the hosts the most kept first for something having gone wrong
// there
export const MOST = Object.freeze({ hosts: 12, projects: 8, wrong: 4 });
// The share of the width the labels of a side may take at the most
const LABEL_SHARE = 0.32;
// The colours of the projects, taken in turn
const COLOURS = 5;
// The width it is drawn at before it is measured
const FIRST_WIDTH = 900;
const BY_KEY = "airlock-flows-by";

/** @type {Record<FlowBy, (one: Flowed) => number>} */
const MEASURES = {
  bytes: (one) => one.bytes_out + one.bytes_in,
  connections: (one) => one.connections,
};

/** @param {Flowed} one */
const wrongOf = (one) => one.failed + one.denied;

/** @returns {Flowed} */
const nothing = () => ({
  connections: 0,
  bytes_out: 0,
  bytes_in: 0,
  failed: 0,
  denied: 0,
  sessions: -1,
});

/**
 * Two of what was carried as one, the sessions not known: a session can
 * be of both
 * @param {Flowed} into
 * @param {Flowed} one
 * @returns {Flowed}
 */
const added = (into, one) => ({
  connections: into.connections + one.connections,
  bytes_out: into.bytes_out + one.bytes_out,
  bytes_in: into.bytes_in + one.bytes_in,
  failed: into.failed + one.failed,
  denied: into.denied + one.denied,
  sessions: -1,
});

/**
 * What the value of a node or a band says, by what is measured
 * @param {number} value
 * @param {FlowBy} by
 */
export const valueSaid = (value, by) =>
  by === "bytes" ? fmt.bytes(value) : fmt.plural(value, "conn");

/**
 * What a label says in so many letters: the name, cut with an ellipsis
 * where it has to be, and the value after it where that leaves the name
 * at least a few letters, or all of it
 * @param {string} name
 * @param {string} value
 * @param {number} letters
 */
export function labelOf(name, value, letters) {
  /** @param {number} room */
  const cut = (room) => (name.length > room ? `${name.slice(0, Math.max(1, room - 1))}…` : name);
  const room = letters - value.length - 1;
  if (room >= Math.min(name.length, 8)) return { name: cut(room), value };
  return { name: cut(letters), value: "" };
}

/**
 * Which of a side are shown, by their places in its list: all of them
 * when they fit with the node of the others the server summed, else the
 * first few where something went wrong, then the most by the measure,
 * with room left for the node of the others
 * @param {readonly Flowed[]} list
 * @param {number} leftOut How many the server summed as one already
 * @param {number} most
 * @param {number} mostWrong
 * @param {(one: Flowed) => number} measure
 */
export function shownOf(list, leftOut, most, mostWrong, measure) {
  const all = list.map((_, at) => at);
  if (list.length + (leftOut ? 1 : 0) <= most) return all;
  const room = most - 1;
  /** @param {number} at */
  const of = (at) => list[at] ?? nothing();
  /** @param {number} a @param {number} b */
  const byValue = (a, b) => measure(of(b)) - measure(of(a)) || a - b;
  const wrong = all
    .filter((at) => wrongOf(of(at)) > 0)
    .sort((a, b) => wrongOf(of(b)) - wrongOf(of(a)) || byValue(a, b))
    .slice(0, Math.min(mostWrong, room));
  const rest = all.filter((at) => !wrong.includes(at)).sort(byValue);
  return [...wrong, ...rest.slice(0, room - wrong.length)];
}

/**
 * The path of a band of a width from x0, y0 to x1, y1, the tops of its
 * ends, curving across the middle
 * @param {number} x0
 * @param {number} y0
 * @param {number} x1
 * @param {number} y1
 * @param {number} width
 */
export function bandPath(x0, y0, x1, y1, width) {
  const middle = (x0 + x1) / 2;
  /** @param {number} value */
  const at = (value) => value.toFixed(1);
  return (
    `M${at(x0)},${at(y0)}C${at(middle)},${at(y0)} ${at(middle)},${at(y1)} ${at(x1)},${at(y1)}` +
    `L${at(x1)},${at(y1 + width)}` +
    `C${at(middle)},${at(y1 + width)} ${at(middle)},${at(y0 + width)} ${at(x0)},${at(y0 + width)}Z`
  );
}

/**
 * A node of a side, not placed yet
 * @param {string} key
 * @param {"project" | "host"} side
 * @param {string} name
 * @param {FlowProject | FlowHost | null} of
 * @param {Flowed} flowed
 * @param {number} more
 * @param {(one: Flowed) => number} measure
 * @returns {FlowNode}
 */
const nodeOf = (key, side, name, of, flowed, more, measure) => ({
  key,
  side,
  name,
  more,
  of,
  flowed,
  value: measure(flowed),
  colour: 0,
  x: 0,
  y: 0,
  height: 0,
  middle: 0,
  label: "",
  said: "",
});

/**
 * The nodes of a side: those shown, then the others summed as one, those
 * not shown and those the server summed
 * @param {readonly (FlowProject | FlowHost)[]} list
 * @param {number[]} shown
 * @param {number} leftOut
 * @param {readonly Flowed[]} summed What went to the others the server summed
 * @param {"project" | "host"} side
 * @param {(one: Flowed) => number} measure
 */
function nodesOf(list, shown, leftOut, summed, side, measure) {
  const nodes = shown.map((at) => {
    const one = /** @type {FlowProject | FlowHost} */ (list[at]);
    return nodeOf(`${side} ${at}`, side, "name" in one ? one.name : one.host, one, one, 0, measure);
  });
  const more = list.length - shown.length + leftOut;
  if (more > 0) {
    const others = [...list.filter((_, at) => !shown.includes(at)), ...summed];
    const flowed = others.reduce(added, nothing());
    nodes.push(
      nodeOf(`${side} more`, side, `${fmt.count(more)} more`, null, flowed, more, measure),
    );
  }
  return nodes;
}

/**
 * Where the nodes of a side go down the drawing, in their order: each in
 * a slot as high as its bar or a line of its label, whichever is more.
 * How high they are in all.
 * @param {FlowNode[]} nodes
 */
function stacked(nodes) {
  let y = 0;
  for (const node of nodes) {
    const slot = Math.max(node.height, SHAPE.row);
    node.y = y + (slot - node.height) / 2;
    node.middle = y + slot / 2;
    y += slot + SHAPE.gap;
  }
  return Math.max(0, y - SHAPE.gap);
}

/** @param {FlowNode} a @param {FlowNode} b */
const othersLast = (a, b) => Number(a.more > 0) - Number(b.more > 0);

/**
 * How the flows are drawn at a width, by what: the nodes shown on each
 * side and the bands between them, each band as thick as its share of
 * what went in all, but no thinner than SHAPE.leastBand, or leastWrong
 * where something went wrong, and each node as high as its bands. The
 * projects by what they carried, the hosts by where the projects they
 * were reached from are, then by what they carried, the others last on
 * each side. By the connections where no bytes were seen carried.
 * @param {Flows} flows
 * @param {FlowBy} asked
 * @param {number} width
 * @returns {FlowLayout}
 */
export function flowLayout(flows, asked, width) {
  const carried = flows.links.some((one) => MEASURES.bytes(one) > 0);
  /** @type {FlowBy} */
  const by = asked === "bytes" && !carried ? "connections" : asked;
  const measure = MEASURES[by];
  const shownProjects = shownOf(flows.projects, flows.projects_left_out, MOST.projects, 0, measure);
  const shownHosts = shownOf(flows.hosts, flows.hosts_left_out, MOST.hosts, MOST.wrong, measure);
  const left = nodesOf(
    flows.projects,
    shownProjects,
    flows.projects_left_out,
    flows.links.filter((one) => one.project < 0),
    "project",
    measure,
  );
  const right = nodesOf(
    flows.hosts,
    shownHosts,
    flows.hosts_left_out,
    flows.links.filter((one) => one.host < 0),
    "host",
    measure,
  );
  const leftAt = new Map(shownProjects.map((at, place) => [at, left[place]]));
  const rightAt = new Map(shownHosts.map((at, place) => [at, right[place]]));
  const leftOthers = left.find((node) => node.more);
  const rightOthers = right.find((node) => node.more);

  // A band of the links that go between the same two nodes, summed
  /** @type {Map<string, { from: FlowNode, to: FlowNode, flowed: Flowed }>} */
  const between = new Map();
  for (const one of flows.links) {
    const from = leftAt.get(one.project) ?? leftOthers;
    const to = rightAt.get(one.host) ?? rightOthers;
    if (!from || !to) continue;
    const key = `${from.key} ${to.key}`;
    const found = between.get(key);
    if (found) found.flowed = added(found.flowed, one);
    else between.set(key, { from, to, flowed: one });
  }
  const total = Array.from(between.values()).reduce((sum, one) => sum + measure(one.flowed), 0);
  const nodes = Math.max(left.length, right.length);
  const span = Math.min(SHAPE.mostSpan, Math.max(SHAPE.leastSpan, nodes * SHAPE.perNode));
  const scale = total > 0 ? span / total : 0;

  /** @type {FlowBand[]} */
  const bands = Array.from(between.entries()).map(([key, { from, to, flowed }]) => {
    const value = measure(flowed);
    const wrong = wrongOf(flowed);
    const width = Math.max(wrong > 0 ? SHAPE.leastWrong : SHAPE.leastBand, value * scale);
    const share = wrong > 0 ? Math.min(1, flowed.connections ? wrong / flowed.connections : 1) : 0;
    const red = share > 0 ? Math.min(width, Math.max(width * share, SHAPE.leastRed)) : 0;
    return {
      key,
      from,
      to,
      flowed,
      value,
      width,
      wrong: red,
      y0: 0,
      y1: 0,
      path: "",
      wrongPath: "",
    };
  });
  for (const node of [...left, ...right]) {
    node.height = bands
      .filter((band) => band.from === node || band.to === node)
      .reduce((sum, band) => sum + band.width, 0);
  }

  // Each project its colour by its place in the server's list, which
  // stays as the bands are drawn by the one or the other
  shownProjects.forEach((at, place) => {
    const node = left[place];
    if (node) node.colour = (at % COLOURS) + 1;
  });
  left.sort((a, b) => othersLast(a, b) || b.value - a.value);
  const place = new Map(left.map((node, at) => [node, at]));
  /** @param {FlowNode} node */
  const centre = (node) => {
    let weight = 0;
    let sum = 0;
    for (const band of bands) {
      if (band.to !== node) continue;
      weight += band.width;
      sum += band.width * (place.get(band.from) ?? 0);
    }
    return weight ? sum / weight : 0;
  };
  const centres = new Map(right.map((node) => [node, centre(node)]));
  right.sort(
    (a, b) =>
      othersLast(a, b) || (centres.get(a) ?? 0) - (centres.get(b) ?? 0) || b.value - a.value,
  );

  const leftHigh = stacked(left);
  const rightHigh = stacked(right);
  const high = Math.max(leftHigh, rightHigh);
  for (const [side, own] of /** @type {const} */ ([
    [left, leftHigh],
    [right, rightHigh],
  ])) {
    const shift = SHAPE.room + (high - own) / 2;
    for (const node of side) {
      node.y += shift;
      node.middle += shift;
    }
  }

  // The labels, in the room each side needs, no more than its share
  /** @param {FlowNode[]} side */
  const letters = (side) =>
    Math.max(0, ...side.map((node) => node.name.length + 1 + valueSaid(node.value, by).length));
  const most = width * LABEL_SHARE;
  const leftRoom = Math.min(most, letters(left) * SHAPE.letter + SHAPE.pad);
  const rightRoom = Math.min(most, letters(right) * SHAPE.letter + SHAPE.pad);
  const leftX = leftRoom;
  const rightX = width - rightRoom - SHAPE.bar;
  for (const [side, x, room] of /** @type {const} */ ([
    [left, leftX, leftRoom],
    [right, rightX, rightRoom],
  ])) {
    // Not a letter less for a room made of so many letters, which the
    // float of their width can leave a hair short of them
    const fit = Math.floor((room - SHAPE.pad) / SHAPE.letter + 1e-6);
    for (const node of side) {
      node.x = x;
      const said = labelOf(node.name, valueSaid(node.value, by), fit);
      node.label = said.name;
      node.said = said.value;
    }
  }

  // Where each band leaves and reaches its nodes: from the top of each,
  // in the order of the nodes at its other end
  for (const node of left) {
    let y = node.y;
    for (const band of bands.filter((one) => one.from === node).sort((a, b) => a.to.y - b.to.y)) {
      band.y0 = y;
      y += band.width;
    }
  }
  for (const node of right) {
    let y = node.y;
    for (const band of bands.filter((one) => one.to === node).sort((a, b) => a.from.y - b.from.y)) {
      band.y1 = y;
      y += band.width;
    }
  }
  const x0 = leftX + SHAPE.bar;
  for (const band of bands) {
    band.path = bandPath(x0, band.y0, rightX, band.y1, band.width);
    if (band.wrong > 0) {
      const foot = band.width - band.wrong;
      band.wrongPath = bandPath(x0, band.y0 + foot, rightX, band.y1 + foot, band.wrong);
    }
  }
  // The thickest drawn first, for the thin ones to show over them
  bands.sort((a, b) => b.width - a.width);
  return { width, height: high + 2 * SHAPE.room, left, right, bands, by };
}

/**
 * What a node is called in its tooltip: a project by its name, a host
 * with its ports, the others of a side by how many they are
 * @param {FlowNode} node
 */
export function nodeTitle(node) {
  if (node.more) return `${node.name} ${node.side === "project" ? "projects" : "hosts"}`;
  const of = node.of;
  if (!of || !("host" in of) || !of.ports.length) return node.name;
  const more = of.ports_left_out ? [`+${fmt.count(of.ports_left_out)}`] : [];
  return `${of.host}:${[...of.ports.map(String), ...more].join(",")}`;
}

/**
 * A row of a tooltip: what, and its value, red where it counts what went
 * wrong, brighter where it is what the bands are as thick as
 * @param {{ what: string, value: string, wrong?: boolean, strong?: boolean }} props
 */
const TipRow = ({ what, value, wrong = false, strong = false }) =>
  h(
    "div",
    { class: cx("tooltip__row", !strong && "tooltip__row--muted") },
    h("span", null, what),
    h("span", null),
    h("span", { class: cx("tooltip__value", wrong && "flow__wrong-count") }, value),
  );

/**
 * What a tooltip says of what was carried, and a line after it
 * @param {{ title: string, flowed: Flowed, by: FlowBy, hint?: string }} props
 */
function Carried({ title, flowed, by, hint }) {
  return [
    h("div", { class: "tooltip__title" }, title),
    h(TipRow, { what: "sent", value: fmt.bytes(flowed.bytes_out), strong: by === "bytes" }),
    h(TipRow, { what: "received", value: fmt.bytes(flowed.bytes_in), strong: by === "bytes" }),
    h(TipRow, {
      what: "connections",
      value: fmt.count(flowed.connections),
      strong: by === "connections",
    }),
    flowed.sessions >= 0
      ? h(TipRow, { what: "sessions", value: fmt.count(flowed.sessions) })
      : null,
    flowed.failed
      ? h(TipRow, { what: "failed", value: fmt.count(flowed.failed), wrong: true })
      : null,
    flowed.denied
      ? h(TipRow, { what: "denied", value: fmt.count(flowed.denied), wrong: true })
      : null,
    hint ? h("div", { class: "tooltip__row--muted" }, hint) : null,
  ];
}

/**
 * What picks a node: whether one can be picked and is, what a click on
 * it does, and what is told of a click
 * @typedef {object} FlowPicking
 * @property {(node: FlowNode) => boolean} can
 * @property {(node: FlowNode) => boolean} picked
 * @property {(node: FlowNode) => string} title
 * @property {(node: FlowNode) => void} onPick
 */

/**
 * What is pointed at: a band or a node, by its key
 * @typedef {{ kind: "band" | "node", key: string } | null} FlowPointed
 */

/**
 * What is told the pointer is over something, and no longer over it:
 * nothing else is let go of, the pointer may be over that already
 * @typedef {(pointed: (now: FlowPointed) => FlowPointed) => void} Point
 */

/**
 * The pointer over a band or a node, and off it
 * @param {Point} point
 * @param {"band" | "node"} kind
 * @param {string} key
 */
const pointing = (point, kind, key) => ({
  over: () => point(() => ({ kind, key })),
  off: () => point((now) => (now?.key === key ? null : now)),
});

/**
 * A node: its bar, its label, and a line as wide as its label and its
 * bar for the pointer, which picks it where it can be
 * @param {{ node: FlowNode, width: number, picking?: FlowPicking, point: Point }} props
 */
function Node({ node, width, picking, point }) {
  const onLeft = node.side === "project";
  const can = Boolean(picking && !node.more && picking.can(node));
  const picked = can && Boolean(picking?.picked(node));
  const { over: pointed, off: left } = pointing(point, "node", node.key);
  const picks =
    can && picking
      ? {
          tabIndex: 0,
          role: "button",
          "aria-pressed": String(picked),
          "aria-label": `${nodeTitle(node)}: ${picking.title(node)}`,
          onClick: () => picking.onPick(node),
          onKeyDown: (/** @type {KeyboardEvent} */ event) => {
            if (event.key !== "Enter" && event.key !== " ") return;
            event.preventDefault();
            picking.onPick(node);
          },
          onFocus: pointed,
          onBlur: left,
        }
      : {};
  return h(
    "g",
    {
      class: cx(
        "flow__node",
        `flow__node--${node.side}`,
        node.colour > 0 && `flow--c${node.colour}`,
        node.more > 0 && "flow__node--others",
        can && "flow__node--picks",
        picked && "is-picked",
      ),
      ...picks,
      onPointerEnter: pointed,
      onPointerLeave: left,
    },
    h("rect", {
      class: "flow__hit",
      x: onLeft ? 0 : node.x,
      y: node.middle - SHAPE.row / 2,
      width: onLeft ? node.x + SHAPE.bar : width - node.x,
      height: SHAPE.row,
    }),
    h("rect", {
      class: "flow__bar",
      x: node.x,
      y: node.y,
      width: SHAPE.bar,
      height: Math.max(1, node.height),
    }),
    h(
      "text",
      {
        class: "flow__label",
        x: onLeft ? node.x - SHAPE.pad : node.x + SHAPE.bar + SHAPE.pad,
        y: node.middle,
        "text-anchor": onLeft ? "end" : "start",
        "dominant-baseline": "central",
      },
      h("tspan", { class: "flow__name" }, node.label),
      node.said ? h("tspan", { class: "flow__value" }, ` ${node.said}`) : null,
    ),
  );
}

/**
 * The flows from the projects to the hosts, with a switch of what the
 * bands are as thick as, kept for the next page
 * @param {{ flows: Flows, title?: string, picking?: FlowPicking }} props
 */
export function FlowChart({ flows, title = "projects to hosts", picking }) {
  const id = useId();
  const body = useRef(/** @type {HTMLDivElement | null} */ (null));
  const width = useWidth(body) || FIRST_WIDTH;
  const [asked, setAsked] = useState(
    /** @returns {FlowBy} */ () => (kept(BY_KEY) === "connections" ? "connections" : "bytes"),
  );
  const [pointed, setPointed] = useState(/** @type {FlowPointed} */ (null));
  const layout = useMemo(() => flowLayout(flows, asked, width), [flows, asked, width]);
  const { by } = layout;
  const carried = flows.links.some((one) => MEASURES.bytes(one) > 0);

  /** @param {FlowBy} next */
  const choose = (next) => {
    setAsked(next);
    keep(BY_KEY, next === "bytes" ? null : "connections");
  };

  const nodes = [...layout.left, ...layout.right];
  const band =
    pointed?.kind === "band" ? layout.bands.find((one) => one.key === pointed.key) : undefined;
  const node = pointed?.kind === "node" ? nodes.find((one) => one.key === pointed.key) : undefined;
  /** @param {FlowBand} one */
  const lit = (one) => (band ? one === band : node ? one.from === node || one.to === node : false);

  const tip = band
    ? {
        x: layout.width / 2,
        top: (band.y0 + band.y1) / 2 + band.width / 2,
        said: h(Carried, {
          title: `${band.from.name} → ${nodeTitle(band.to)}`,
          flowed: band.flowed,
          by,
        }),
      }
    : node
      ? {
          x: node.side === "project" ? node.x + SHAPE.bar : node.x,
          top: node.middle,
          said: h(Carried, {
            title: nodeTitle(node),
            flowed: node.flowed,
            by,
            hint: picking && !node.more && picking.can(node) ? picking.title(node) : undefined,
          }),
        }
      : null;

  return h(
    "figure",
    { class: "chart flow", "aria-labelledby": `${id}-title` },
    h(
      "figcaption",
      { class: "chart__head" },
      h("span", { class: "chart__title", id: `${id}-title` }, title),
      h(
        "div",
        { class: "chart__legend" },
        layout.bands.some((one) => one.wrong > 0)
          ? h(LegendItem, { which: "miss", label: "failed or denied" })
          : null,
      ),
      h(
        "div",
        { class: "segs flow__by", role: "group", "aria-label": "Draw the bands as thick as" },
        /** @type {const} */ ([
          ["bytes", "bytes", "As thick as the bytes sent and received"],
          ["connections", "conns", "As thick as the connections"],
        ]).map(([value, label, said]) =>
          h(
            "button",
            {
              class: "seg",
              type: "button",
              "aria-pressed": String(by === value),
              disabled: value === "bytes" && !carried,
              title: value === "bytes" && !carried ? "No bytes were seen carried" : said,
              onClick: () => choose(value),
            },
            label,
          ),
        ),
      ),
    ),
    h(
      "div",
      { ref: body, class: "chart__body flow__body" },
      h(
        "svg",
        {
          class: "flow__svg",
          viewBox: `0 0 ${layout.width} ${layout.height}`,
          width: layout.width,
          height: layout.height,
          role: "group",
          "aria-label": `${fmt.plural(layout.left.length, "project")} to ${fmt.plural(layout.right.length, "host")}, the bands as thick as the ${by}`,
          onPointerLeave: () => setPointed(null),
        },
        h(
          "g",
          { class: cx("flow__bands", pointed !== null && "is-pointed") },
          layout.bands.map((one) => {
            const { over, off } = pointing(setPointed, "band", one.key);
            return h(
              "g",
              {
                key: one.key,
                class: cx(
                  "flow__band",
                  one.from.colour > 0 ? `flow--c${one.from.colour}` : "flow--others",
                  lit(one) && "is-lit",
                ),
                onPointerEnter: over,
                onPointerLeave: off,
              },
              h("path", { class: "flow__fill", d: one.path }),
              one.wrongPath ? h("path", { class: "flow__red", d: one.wrongPath }) : null,
            );
          }),
        ),
        h(
          "g",
          { class: "flow__nodes" },
          nodes.map((one) =>
            h(Node, { key: one.key, node: one, width: layout.width, picking, point: setPointed }),
          ),
        ),
      ),
      h(Tooltip, {
        x: tip ? tip.x : null,
        width: layout.width,
        top: tip?.top,
        className: "flow__tip",
        children: tip?.said,
      }),
    ),
  );
}
