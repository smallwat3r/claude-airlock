// The programs a conversation's sandbox started, as a tree over time (see
// GET .../processes): each program a box from when it started for as long
// as it ran, under the program that started it, what started others at
// the top. Programs that ran side by side under one program are stacked
// under it, each with what it started. What went wrong is red, a program
// whose end is not known is open at its end: it runs still, of a session
// that runs. A connection a program opened is a tick at its foot. Boxes
// too narrow to tell apart are drawn as one, which a click zooms in on.
// A pause longer than FOLDING.after while no program ran is folded to a
// narrow gap, as on the timeline but shorter ones: programs run in
// bursts, a call's, between the model's steps. The one program that
// started everything else and nothing but it, the sandbox's init, is
// left out: Claude Code is at the top. A program of another session of
// the project, which the trace holds too, is named with its container.
//
// Dragging across it zooms in on that time. A click on a program lists it
// and what it started below (tree:N), a click again all of them. With the
// focus on it, the arrow keys go from one program to the next and Enter
// does what a click does, Escape lets go of it, then zooms out.

import { h } from "preact";
import { useMemo, useRef, useState } from "preact/hooks";
import { useRunTo } from "../clock.js";
import { cx, keyStep, stepped } from "../dom.js";
import { followQuery } from "../filters.js";
import * as fmt from "../format.js";
import { useWidth } from "../hooks.js";
import { link } from "../router.js";
import { LegendItem, placeIn, Tooltip } from "./chart.js";
import { outcomeOf } from "./events.js";
import { axisLabels, foldedAxis, LABEL } from "./timeline.js";

/** @import { ProcessesAnswer, TreeCall, TreeProgram } from "../types" */

// The sizes of the drawing, in pixels: a row and a box on it, the room
// right of the plot, the axis and how far its labels rise over its foot,
// the narrowest box drawn alone and the least it is named in beside its
// name, a letter of a name, how far in a name starts, and a tick
const SIZE = Object.freeze({
  row: 16,
  box: 13,
  right: 8,
  axis: 20,
  labelRise: 6,
  leastBox: 3,
  nameRoom: 6,
  letter: 6.6,
  nameX: 3,
  tick: 4,
});
// The most rows drawn: programs that would go further down are counted
export const MOST_ROWS = 24;
// How the pauses are folded (see foldedAxis of timeline.js): those longer
// than after seconds to width pixels, all of them taking share of the
// width at most, and the least a burst between them is drawn as, in
// seconds
const FOLDING = Object.freeze({ after: 10, width: 6, share: 0.2, least: 2 });
// The pointer: how far off a box it still points it, and how far a drag
// goes before it zooms rather than clicks
const POINTER = Object.freeze({ near: 3, leastDrag: 6 });
// The width it is drawn at before it is measured
const FIRST_WIDTH = 900;
// The room on either side of what a click on boxes drawn as one zooms in
// on, of its time
const ZOOM_ROOM = 0.05;

/**
 * A program as the layout places it: its place in the answer's list, its
 * row, and from when to when it is drawn
 * @typedef {{ p: number, row: number, from: number, to: number }} Placed
 */

/**
 * What is drawn that a pointer can point: one program, or several drawn
 * as one, each with where it is
 * @typedef {{ key: string, row: number, x0: number, x1: number, t: number }} At
 * @typedef {At & ({ kind: "program", p: number }
 *   | { kind: "many", ps: number[], failed: number, from: number, to: number })} Drawn
 */

/**
 * When a program is drawn to: when it ended, or end where that is not
 * known, and never before it started
 * @param {TreeProgram} one
 * @param {number} end
 */
export const drawnTo = (one, end) =>
  fmt.isNumber(one.ran) ? one.t + Math.max(0, one.ran) : Math.max(one.t, end);

/**
 * The programs each program started, by its place in the list, and those
 * none of them started. A program said to be started by one after it, or
 * by itself, is taken for one none started: the list is the session's.
 * @param {readonly TreeProgram[]} programs
 */
export function childrenOf(programs) {
  /** @type {number[][]} */
  const children = programs.map(() => []);
  /** @type {number[]} */
  const roots = [];
  programs.forEach((one, place) => {
    const up = one.up;
    if (up !== null && up >= 0 && up < place) children[up]?.push(place);
    else roots.push(place);
  });
  return { children, roots };
}

/**
 * The programs at the top of the tree: those none of the others started,
 * but where one alone started everything else and it started one alone,
 * the sandbox's init starting Claude Code, that one. Once: a line of
 * programs each starting the next is drawn whole.
 * @param {readonly number[]} roots
 * @param {readonly number[][]} children
 */
export function topOf(roots, children) {
  const [only] = roots;
  const under = only === undefined ? undefined : children[only];
  return roots.length === 1 && under?.length === 1 ? under : roots;
}

/**
 * Where each program is drawn: on its own row, what it started packed
 * under it, those that ran side by side each on rows of their own, and
 * one that ran after another on the same rows where they are free by
 * then. Each block as tall as what it holds. The tree from its top (see
 * topOf), what is over it left out. A program whose row would be
 * MOST_ROWS or further is left out, and counted. end: what a program
 * whose end is not known is drawn to, see drawnTo.
 * @param {readonly TreeProgram[]} programs
 * @param {number} end
 * @param {number} [most]
 */
export function treeLayout(programs, end, most = MOST_ROWS) {
  const { children, roots } = childrenOf(programs);
  // Each program's block: how many rows it takes, when the latest program
  // in it ends, and the row it starts on within the block it is packed
  // in. The row of each program is worked out once, in a walk from the
  // top, and the rows taken in a block are kept as one run for each block
  // packed in it, not row by row: a line of programs each starting the
  // next costs no more than its length.
  /** @type {number[]} */
  const height = [];
  /** @type {number[]} */
  const to = [];
  /** @type {number[]} */
  const offset = [];
  /**
   * The blocks of programs packed under one another, see treeLayout,
   * each from the row given down: how many rows they take with those
   * over them, and when the latest of them ends
   * @param {readonly number[]} places
   * @param {number} top
   */
  const packed = (places, top) => {
    /** @type {Taken[]} */
    const taken = [];
    let rows = 0;
    let last = -Infinity;
    for (const place of places) {
      const at = firstFree(taken, height[place], programs[place]?.t ?? 0);
      take(taken, at, height[place], to[place]);
      offset[place] = top + at;
      rows = Math.max(rows, at + height[place]);
      last = Math.max(last, to[place]);
    }
    return { height: top + rows, to: last };
  };
  // Those a program started come after it: each is made before it
  for (let place = programs.length - 1; place >= 0; place -= 1) {
    const one = /** @type {TreeProgram} */ (programs[place]);
    const under = packed(children[place] ?? [], 1);
    height[place] = Math.max(1, under.height);
    to[place] = Math.max(drawnTo(one, end), under.to);
  }
  const heads = topOf(roots, children);
  const all = packed(heads, 0);
  /** @type {Placed[]} */
  const placed = [];
  let left = 0;
  // Each program with its row, before those it started in their order:
  // the last pushed is the next taken
  /** @type {[number, number][]} */
  const next = [];
  for (let k = heads.length - 1; k >= 0; k -= 1) next.push([heads[k], offset[heads[k]]]);
  while (next.length) {
    const [p, row] = /** @type {[number, number]} */ (next.pop());
    const one = /** @type {TreeProgram} */ (programs[p]);
    if (row >= most) left += 1;
    else placed.push({ p, row, from: one.t, to: drawnTo(one, end) });
    const under = children[p] ?? [];
    for (let k = under.length - 1; k >= 0; k -= 1) next.push([under[k], row + offset[under[k]]]);
  }
  placed.sort((a, b) => a.from - b.from || a.row - b.row);
  return { placed, rows: Math.min(most, all.height), left };
}

/**
 * Rows of a block taken by a block packed in it: the first, the one past
 * the last, and until when. In the order of their rows, none over
 * another.
 * @typedef {{ first: number, past: number, until: number }} Taken
 */

/**
 * The first row from which so many rows are all free by a time: past
 * each run of rows taken until later that they would reach
 * @param {readonly Taken[]} taken
 * @param {number} height
 * @param {number} from
 */
function firstFree(taken, height, from) {
  let at = 0;
  for (const run of taken) {
    if (run.first >= at + height) break;
    if (run.until > from && run.past > at) at = run.past;
  }
  return at;
}

/**
 * Takes so many rows from at, until a time: the runs they cover go, one
 * they cover in part keeps its rows past them. None of them starts before
 * at, the first row or the end of a run (see firstFree).
 * @param {Taken[]} taken
 * @param {number} at
 * @param {number} height
 * @param {number} until
 */
function take(taken, at, height, until) {
  const past = at + height;
  let first = taken.length;
  while (first > 0 && taken[first - 1].first >= at) first -= 1;
  let after = first;
  while (after < taken.length && taken[after].past <= past) after += 1;
  const cut = taken[after];
  if (cut && cut.first < past) cut.first = past;
  taken.splice(first, after - first, { first: at, past, until });
}

/**
 * The spans of time something happened in, for the axis to fold the
 * pauses between: each program that started none from when it started to
 * when it is drawn to, the others at the moment they started, in order
 * and joined where they meet
 * @param {readonly TreeProgram[]} programs
 * @param {number} end
 * @returns {[number, number][]}
 */
export function treeSpans(programs, end) {
  const { children } = childrenOf(programs);
  /** @type {[number, number][]} */
  const spans = programs.map((one, place) =>
    children[place]?.length ? [one.t, one.t] : [one.t, drawnTo(one, end)],
  );
  spans.sort((a, b) => a[0] - b[0]);
  /** @type {[number, number][]} */
  const joined = [];
  for (const [from, to] of spans) {
    const last = joined.at(-1);
    if (last && from <= last[1]) last[1] = Math.max(last[1], to);
    else joined.push([from, to]);
  }
  return joined;
}

/**
 * What is drawn of the programs placed, within an axis: each as wide as
 * its time, and on each row those narrower than SIZE.leastBox that touch
 * drawn as one, which holds their places in the list and says how many
 * went wrong. In the order of time.
 * @param {readonly Placed[]} placed
 * @param {readonly TreeProgram[]} programs
 * @param {{ x: (t: number) => number, from: number, to: number }} axis
 */
export function drawnOf(placed, programs, axis) {
  /** @type {Drawn[]} */
  const drawn = [];
  /** @type {Map<number, Drawn & { kind: "many" }>} */
  const open = new Map();
  for (const one of placed) {
    if (one.to < axis.from || one.from > axis.to) continue;
    const x0 = axis.x(one.from);
    const x1 = axis.x(one.to);
    const failed = programs[one.p]?.failed ? 1 : 0;
    if (x1 - x0 >= SIZE.leastBox) {
      const key = `p-${one.p}`;
      drawn.push({ key, kind: "program", p: one.p, row: one.row, x0, x1, t: one.from });
      continue;
    }
    const many = open.get(one.row);
    if (many && x0 <= many.x1 + 1) {
      many.x1 = Math.max(many.x1, x1, many.x0 + 1);
      many.ps.push(one.p);
      many.failed += failed;
      many.to = Math.max(many.to, one.to);
      continue;
    }
    /** @type {Drawn & { kind: "many" }} */
    const started = {
      key: `m-${one.p}`,
      kind: "many",
      row: one.row,
      x0,
      x1: Math.max(x1, x0 + 1),
      t: one.from,
      ps: [one.p],
      failed,
      from: one.from,
      to: one.to,
    };
    open.set(one.row, started);
    drawn.push(started);
  }
  return drawn;
}

/**
 * What a pointer at a place of a row points: what is drawn there, or
 * within POINTER.near of it, the nearest
 * @param {readonly Drawn[]} drawn
 * @param {number} row
 * @param {number} x
 */
export function pointedAt(drawn, row, x) {
  /** @type {Drawn | null} */
  let best = null;
  let bestOff = Infinity;
  for (const one of drawn) {
    if (one.row !== row || one.x0 - POINTER.near > x || one.x1 + POINTER.near < x) continue;
    const off = x < one.x0 ? one.x0 - x : x > one.x1 ? x - one.x1 : 0;
    if (off < bestOff) {
      best = one;
      bestOff = off;
    }
  }
  return best;
}

/**
 * The places in the list of a program and of every program under it
 * @param {readonly TreeProgram[]} programs
 * @param {number} place
 */
export function underOf(programs, place) {
  const { children } = childrenOf(programs);
  const found = new Set([place]);
  const left = [place];
  while (left.length) {
    for (const child of children[/** @type {number} */ (left.pop())] ?? []) {
      found.add(child);
      left.push(child);
    }
  }
  return found;
}

/**
 * What the tree holds, said in a line for those who do not see it
 * @param {ProcessesAnswer} answer
 * @param {number} first
 * @param {number} last
 */
export function treeSaid(answer, first, last) {
  const failed = answer.programs.filter((one) => one.failed).length;
  return [
    fmt.plural(answer.all, "program"),
    `from ${fmt.timeAmong(first, first, last)} to ${fmt.timeAmong(last, first, last)}`,
    failed ? `${fmt.count(failed)} failed` : "",
  ]
    .filter(Boolean)
    .join(", ");
}

/**
 * The times the axis names: the round ones axisLabels gives, without the
 * lengths of the folds, too many and too narrow to say each. Where these
 * are fewer than two, as on a narrow drawing of programs far apart, also
 * the start of each run between folds, from the first, as far as there
 * is room, each written from where its run starts.
 * @param {import("./timeline.js").Axis} axis
 * @param {(t: number) => string} timeSaid
 * @param {number} end
 * @returns {{ t: number, said: string, start: boolean }[]}
 */
export function treeTicks(axis, timeSaid, end) {
  const round = axisLabels({ ...axis, folds: [] }, timeSaid, end).ticks.map((one) => ({
    ...one,
    start: false,
  }));
  if (round.length >= 2) return round;
  const width = (/** @type {string} */ said) => said.length * LABEL.letter;
  /** @type {[number, number][]} */
  const taken = round.map(({ t, said }) => [
    axis.x(t) - width(said) / 2,
    axis.x(t) + width(said) / 2,
  ]);
  const starts = [];
  for (const run of axis.runs) {
    const said = timeSaid(run.from);
    const from = run.x0;
    const to = from + width(said);
    if (
      to > end ||
      taken.some(([left, right]) => from < right + LABEL.gap && to + LABEL.gap > left)
    )
      continue;
    taken.push([from, to]);
    starts.push({ t: run.from, said, start: true });
  }
  return [...round, ...starts].sort((one, other) => one.t - other.t);
}

/**
 * What the tree leaves out, said in a line: the programs past the first
 * the answer holds, and those further down than its rows. Empty where it
 * draws all.
 * @param {ProcessesAnswer} answer
 * @param {number} left
 */
export function treeCutSaid(answer, left) {
  const cut = answer.all > answer.programs.length;
  return [
    cut
      ? `the first ${fmt.count(answer.programs.length)} of ${fmt.plural(answer.all, "program")} are drawn`
      : "",
    left > 0 ? `${fmt.plural(left, "program")} further down than ${MOST_ROWS} rows are not` : "",
  ]
    .filter(Boolean)
    .join(", ");
}

/**
 * The tag of a program of another session of the project than the
 * conversation's own, as the lines of a trace tag them: the container it
 * ran in, empty for one of its own
 * @param {{ container: string }} one
 */
export const containerTag = (one) => (one.container ? `[${one.container}]` : "");

/**
 * A program's name, after its tag where it has one (see containerTag)
 * @param {TreeProgram} one
 */
const taggedName = (one) => (one.container ? `${containerTag(one)} ${one.name || "?"}` : one.name);

/**
 * How long a program ran, as its tooltip says it
 * @param {TreeProgram} one
 * @param {boolean} live
 */
export const ranSaid = (one, live) =>
  fmt.isNumber(one.ran) ? fmt.gap(one.ran) : live ? "runs still" : "its end was not recorded";

/**
 * What the tooltip says of what is pointed: its title, in red where it
 * went wrong, and its rows, a row without a name a line of its own
 * @param {Drawn} one
 * @param {ProcessesAnswer} answer
 * @param {number} first
 * @param {number} last
 * @param {boolean} live
 * @returns {{ title: string, wrong: boolean, rows: [string, string][] }}
 */
export function pointedSaid(one, answer, first, last, live) {
  /** @param {number} t */
  const at = (t) => fmt.timeAmong(t, first, last);
  if (one.kind === "many") {
    return {
      title: fmt.plural(one.ps.length, "program"),
      wrong: one.failed > 0,
      rows: [
        ["from", at(one.from)],
        ["to", at(one.to)],
        ...(one.failed
          ? [/** @type {[string, string]} */ (["failed", fmt.count(one.failed)])]
          : []),
        ["", "a click zooms in on them"],
      ],
    };
  }
  const program = /** @type {TreeProgram} */ (answer.programs[one.p]);
  const up = program.up === null ? undefined : answer.programs[program.up];
  /** @type {TreeCall | undefined} */
  const call = program.call ? answer.calls[program.call] : undefined;
  const refused = program.opened.filter(([, bad]) => bad).length;
  /** @type {[string, string][]} */
  const rows = [
    ["", program.line],
    ["started", at(program.t)],
    ["ran", ranSaid(program, live)],
  ];
  // Failed with no code told: the call it ran under failed
  if (program.exit || program.failed) rows.push(["ended", program.exit || "code not told"]);
  if (up) rows.push(["from", up.name]);
  if (call) rows.push(["call", `${call.tool}, ${outcomeOf(call)}`]);
  if (call?.why) rows.push(["", call.why]);
  if (program.opens)
    rows.push([
      "opened",
      `${fmt.plural(program.opens, "connection")}${refused ? `, ${fmt.count(refused)} went wrong` : ""}`,
    ]);
  return { title: taggedName(program) || "?", wrong: program.failed, rows };
}

/**
 * The head of the tree: its title, what it holds, its legend, and,
 * zoomed in, a button that zooms out. Of a program whose tree is listed,
 * a link to the call it ran under in the events.
 * @param {{ summary: string, failed: boolean, open: boolean, net: boolean, live: boolean, folded: boolean, zoom: boolean, call: TreeCall | null, follow: string, slug: string, id: string, onZoomOut: () => void }} props
 */
function TreeHead(props) {
  const { summary, failed, open, net, live, folded, zoom, call, follow, slug, id, onZoomOut } =
    props;
  /** @param {string} which @param {string} label */
  const item = (which, label) => h(LegendItem, { which, label, family: "flame__swatch" });
  const q = follow ? followQuery(follow) : "";
  return h(
    "div",
    { class: "chart__head flame__head" },
    h("span", { class: "chart__title" }, "process tree"),
    h("span", { class: "text-quiet" }, summary),
    h(
      "span",
      { class: "chart__legend", "aria-hidden": "true" },
      item("program", "program"),
      failed ? item("failed", "failed") : null,
      open ? item("open", live ? "running" : "end not recorded") : null,
      net ? item("net", "connection") : null,
      folded ? item("fold", "pause folded") : null,
    ),
    call && q
      ? h(
          "a",
          {
            class: "link flame__events",
            href: link.events(slug, id, q),
            title: `The call it ran under, in the events: ${q}`,
          },
          `its ${call.tool} call`,
        )
      : null,
    zoom
      ? h(
          "button",
          {
            type: "button",
            class: "btn btn--sm",
            onClick: onZoomOut,
            title: "Show all of it again (Escape)",
          },
          "zoom out",
        )
      : null,
  );
}

/**
 * The shape of what is drawn: a program's box with its name where it
 * fits and a tick for each connection it opened, or programs drawn as one
 * @param {Drawn} one
 * @param {ProcessesAnswer} answer
 * @param {(t: number) => number} x
 * @param {Set<number> | null} under
 */
function shapeOf(one, answer, x, under) {
  const top = one.row * SIZE.row;
  if (one.kind === "many") {
    const faded = under !== null && !one.ps.some((p) => under.has(p));
    return h("rect", {
      key: one.key,
      class: cx(
        "flame__many",
        one.failed > 0 && "flame__many--failed",
        faded && "flame__box--faded",
      ),
      x: one.x0,
      y: top,
      width: one.x1 - one.x0,
      height: SIZE.box,
    });
  }
  const program = /** @type {TreeProgram} */ (answer.programs[one.p]);
  const width = one.x1 - one.x0;
  // Of another session, its name with its container or none
  const name = taggedName(program);
  const named = name.length * SIZE.letter + SIZE.nameRoom <= width;
  const foot = top + SIZE.box;
  const faded = under !== null && !under.has(one.p);
  return h(
    "g",
    { key: one.key, class: faded ? "flame__box--faded" : undefined },
    h("rect", {
      class: cx(
        "flame__box",
        program.failed && "flame__box--failed",
        !fmt.isNumber(program.ran) && "flame__box--open",
      ),
      x: one.x0 + 0.5,
      y: top + 0.5,
      width: Math.max(1, width - 1),
      height: SIZE.box - 1,
    }),
    program.opened.map(([t, bad], place) => {
      const at = x(t);
      if (at < one.x0 || at > one.x1) return null;
      return h("line", {
        key: place,
        class: cx("flame__tick", bad && "flame__tick--failed"),
        x1: at,
        x2: at,
        y1: foot - SIZE.tick,
        y2: foot,
      });
    }),
    named
      ? h(
          "text",
          {
            class: "flame__name",
            x: one.x0 + SIZE.nameX,
            y: top + SIZE.box / 2,
            "dominant-baseline": "middle",
          },
          name,
        )
      : null,
  );
}

/**
 * The programs of a conversation as a tree over time, see the module.
 * picked: the place of the event of the program whose tree the list
 * below shows, null for none, onPick told the place of one clicked.
 * live: whether its session runs. tail: whether its trace is read again
 * as it writes it: what runs still then runs on to now, but while zoomed
 * in.
 * @param {{ answer: ProcessesAnswer, picked: number | null, onPick: (i: number) => void, live: boolean, tail: boolean, slug: string, id: string }} props
 */
export function ProcessTree({ answer, picked, onPick, live, tail, slug, id }) {
  const body = useRef(/** @type {HTMLDivElement | null} */ (null));
  const svg = useRef(/** @type {SVGSVGElement | null} */ (null));
  const width = useWidth(body) || FIRST_WIDTH;
  const [zoom, setZoom] = useState(/** @type {[number, number] | null} */ (null));
  const [chosen, setChosen] = useState(/** @type {string | null} */ (null));
  const [drag, setDrag] = useState(/** @type {{ x0: number, x1: number } | null} */ (null));
  const perPixel = useRef(1);
  const { programs } = answer;
  const known = useMemo(() => {
    const last = programs.reduce((most, one) => Math.max(most, drawnTo(one, -Infinity)), -Infinity);
    return fmt.isNumber(answer.end) ? Math.max(answer.end, last) : last;
  }, [programs, answer.end]);
  const until = useRunTo(tail && !zoom, perPixel);
  const end = until === null ? known : Math.max(known, until);
  // Placed as of what is known: whatever end is drawn to, a program that
  // runs still overlaps every one started after it, so the rows are the
  // same
  const layout = useMemo(() => treeLayout(programs, known), [programs, known]);
  const spans = useMemo(() => treeSpans(programs, end), [programs, end]);
  const plotWidth = Math.max(1, width - SIZE.right);
  const axis = useMemo(
    () => foldedAxis(spans, zoom, 0, plotWidth, FOLDING),
    [spans, zoom, plotWidth],
  );
  perPixel.current = axis.scale > 0 ? 1 / axis.scale : 1;
  const placed = useMemo(
    () =>
      until === null
        ? layout.placed
        : layout.placed.map((one) => {
            const program = /** @type {TreeProgram} */ (programs[one.p]);
            return fmt.isNumber(program.ran) ? one : { ...one, to: drawnTo(program, end) };
          }),
    [layout, programs, until, end],
  );
  const drawn = useMemo(() => drawnOf(placed, programs, axis), [placed, programs, axis]);
  const byKey = useMemo(() => new Map(drawn.map((one) => [one.key, one])), [drawn]);
  const pickedPlace = picked === null ? -1 : programs.findIndex((one) => one.i === picked);
  const under = useMemo(
    () => (pickedPlace < 0 ? null : underOf(programs, pickedPlace)),
    [programs, pickedPlace],
  );
  const shapes = useMemo(
    () =>
      h(
        "g",
        null,
        drawn.map((one) => shapeOf(one, answer, axis.x, under)),
      ),
    [drawn, answer, axis, under],
  );
  const rowsHeight = layout.rows * SIZE.row;
  const height = rowsHeight + SIZE.axis;
  const first = programs[0]?.t ?? axis.from;
  const last = end;
  const ticks = useMemo(
    () => treeTicks(axis, (t) => fmt.timeAmong(t, first, last), plotWidth + SIZE.right),
    [axis, first, last, plotWidth],
  );
  const shown = chosen === null ? null : (byKey.get(chosen) ?? null);
  const summary = treeSaid(answer, first, last);
  const pickedProgram = pickedPlace < 0 ? null : programs[pickedPlace];
  const pickedCall = pickedProgram?.call ? (answer.calls[pickedProgram.call] ?? null) : null;

  /**
   * What is drawn at a place of the drawing, none off the rows
   * @param {{ x: number, y: number }} place
   */
  const pointedOf = ({ x, y }) =>
    y >= 0 && y < rowsHeight ? pointedAt(drawn, Math.floor(y / SIZE.row), x) : null;

  /**
   * Do what a click on what is drawn does: list a program and what it
   * started, or zoom in on programs drawn as one
   * @param {Drawn} one
   */
  const activate = (one) => {
    if (one.kind === "many") {
      const room = Math.max(1, one.to - one.from) * ZOOM_ROOM;
      setZoom([one.from - room, one.to + room]);
      setChosen(null);
      return;
    }
    const program = programs[one.p];
    if (program) onPick(program.i);
  };

  /** @param {PointerEvent} event */
  const onPointerDown = (event) => {
    if (event.button !== 0) return;
    const { x } = placeIn(svg.current, event, width);
    /** @type {Element} */ (event.currentTarget).setPointerCapture(event.pointerId);
    setDrag({ x0: x, x1: x });
  };
  /** @param {PointerEvent} event */
  const onPointerMove = (event) => {
    const place = placeIn(svg.current, event, width);
    if (drag) {
      setDrag({ ...drag, x1: Math.max(0, Math.min(plotWidth, place.x)) });
      return;
    }
    setChosen(pointedOf(place)?.key ?? null);
  };
  /** @param {PointerEvent} event */
  const onPointerUp = (event) => {
    if (!drag) return;
    const place = placeIn(svg.current, event, width);
    setDrag(null);
    if (Math.abs(place.x - drag.x0) >= POINTER.leastDrag) {
      const from = axis.t(Math.min(place.x, drag.x0));
      const to = axis.t(Math.max(place.x, drag.x0));
      if (to > from) {
        setZoom([from, to]);
        setChosen(null);
      }
      return;
    }
    const one = pointedOf(place);
    if (one) activate(one);
  };

  /** @param {KeyboardEvent} event */
  const onKeyDown = (event) => {
    if (event.key === "Escape") {
      if (chosen !== null) setChosen(null);
      else if (zoom) setZoom(null);
      else return;
      event.preventDefault();
      return;
    }
    if (event.key === "Enter") {
      if (shown) {
        activate(shown);
        event.preventDefault();
      }
      return;
    }
    const step = keyStep(event.key);
    if (step === null || !drawn.length) return;
    event.preventDefault();
    const at = drawn.findIndex((one) => one.key === chosen);
    setChosen(drawn[stepped(drawn.length, at, step)]?.key ?? null);
  };

  const tip = shown ? pointedSaid(shown, answer, first, last, live) : null;
  const cut = treeCutSaid(answer, layout.left);
  const pickedDrawn = pickedPlace < 0 ? null : (byKey.get(`p-${pickedPlace}`) ?? null);

  return h(
    "section",
    { class: "flame", "aria-label": "process tree" },
    h(TreeHead, {
      summary,
      failed: programs.some((one) => one.failed),
      open: programs.some((one) => !fmt.isNumber(one.ran)),
      net: programs.some((one) => one.opens > 0),
      live,
      folded: axis.folds.length > 0,
      zoom: zoom !== null,
      call: pickedCall,
      follow: pickedProgram?.call ?? "",
      slug,
      id,
      onZoomOut: () => setZoom(null),
    }),
    h(
      "div",
      {
        class: "flame__body",
        ref: body,
        tabIndex: 0,
        role: "group",
        "aria-label": `process tree, ${summary}. Drag across it to zoom in. The arrow keys go from one program to the next, Enter lists a program and what it started below`,
        onKeyDown,
        onBlur: () => setChosen(null),
      },
      h(
        "svg",
        {
          ref: svg,
          class: cx("flame__svg", drag && "flame__svg--dragging"),
          viewBox: `0 0 ${width} ${height}`,
          width,
          height,
          "aria-hidden": "true",
        },
        axis.folds.map((fold) =>
          h("rect", {
            key: `fold-${fold.x}`,
            class: "flame__fold",
            x: fold.x,
            y: 0,
            width: fold.width,
            height: rowsHeight,
          }),
        ),
        ticks.map(({ t, said, start }) =>
          h(
            "g",
            { key: `tick-${t}` },
            h("line", {
              class: "chart__grid",
              x1: axis.x(t),
              x2: axis.x(t),
              y1: 0,
              y2: rowsHeight,
            }),
            h(
              "text",
              {
                class: "chart__tick",
                x: axis.x(t),
                y: height - SIZE.labelRise,
                "text-anchor": start ? "start" : "middle",
              },
              said,
            ),
          ),
        ),
        until !== null && end <= axis.to
          ? h("line", {
              class: "flame__now",
              x1: axis.x(end),
              x2: axis.x(end),
              y1: 0,
              y2: rowsHeight,
            })
          : null,
        shapes,
        pickedDrawn
          ? h("rect", {
              class: "flame__picked",
              x: pickedDrawn.x0 - 1,
              y: pickedDrawn.row * SIZE.row - 1,
              width: pickedDrawn.x1 - pickedDrawn.x0 + 2,
              height: SIZE.box + 2,
            })
          : null,
        shown
          ? h("rect", {
              class: "flame__pointed",
              x: shown.x0 - 2,
              y: shown.row * SIZE.row - 2,
              width: shown.x1 - shown.x0 + 4,
              height: SIZE.box + 4,
            })
          : null,
        drag
          ? h("rect", {
              class: "flame__drag",
              x: Math.min(drag.x0, drag.x1),
              y: 0,
              width: Math.abs(drag.x1 - drag.x0),
              height: rowsHeight,
            })
          : null,
        h("rect", {
          class: cx("chart__hit", shown && "flame__hit--link"),
          x: 0,
          y: 0,
          width: plotWidth,
          height,
          onPointerDown,
          onPointerMove,
          onPointerUp,
          onPointerCancel: () => setDrag(null),
          onPointerLeave: () => drag || setChosen(null),
          onDblClick: () => setZoom(null),
        }),
      ),
      h(
        Tooltip,
        {
          x: shown ? (Math.max(0, shown.x0) + Math.min(plotWidth, shown.x1)) / 2 : null,
          width,
          top: shown ? (shown.row + 1) * SIZE.row + 2 : undefined,
          className: "flame__tip",
        },
        tip
          ? [
              h("div", { class: cx("tooltip__title", tip.wrong && "text-critical") }, tip.title),
              tip.rows.map(([name, value], place) =>
                h(
                  "div",
                  { key: place, class: cx("flame__tip-row", !name && "flame__tip-row--line") },
                  name ? h("span", { class: "tooltip__name" }, name) : null,
                  h("span", { class: "tooltip__value" }, value),
                ),
              ),
            ]
          : null,
      ),
    ),
    cut ? h("p", { class: "unlisted" }, cut) : null,
  );
}
