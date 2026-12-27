// The files a conversation changed as a map (see FilesMap): a box for
// each, as large as the lines its calls changed, within a box for each
// directory, the files of the project apart from those outside it. The
// colour of a box says how much of what changed in it was added against
// removed, amber stripes that it is outside the project, a red edge that
// a call on it failed. A directory too small to show its files is one box
// that counts them, and files too small to see among those of a
// directory are one box too. Pointing at a box says what it holds, and a
// click chooses it, for the list under the map to show its files alone:
// the list holds the same, as a table.

import { h } from "preact";
import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import { cx, keyStep, stepped } from "../dom.js";
import * as fmt from "../format.js";
import { useWidth } from "../hooks.js";
import { Tooltip } from "./chart.js";

/** @import { ReviewFile } from "../types" */

/**
 * What the files of a box come to: how many they are, the calls that
 * changed them, the lines added and removed, the calls that failed, and
 * when they were last changed
 * @typedef {object} Tally
 * @property {number} files
 * @property {number} calls
 * @property {number} added
 * @property {number} removed
 * @property {number} failed
 * @property {number} last
 */

/**
 * A directory or a file of the map: its name as its box says it, its
 * path whole, the file of a file, what is in a directory, its weight,
 * which its area is the share of, and what it comes to. outside: of the
 * directory that holds the files outside the project.
 * @typedef {object} Branch
 * @property {string} name
 * @property {string} path
 * @property {ReviewFile | null} file
 * @property {Branch[]} children
 * @property {number} weight
 * @property {Tally} tally
 * @property {boolean} [outside]
 */

/**
 * A box drawn, where it is in whole pixels and what it comes to: a
 * directory with what it holds in it under its name (dir), a directory
 * too small for them, as one (fold), files too small to see among those
 * of a directory, as one (more), or a file. paths: the files it holds.
 * outside: whether they are outside the project. top: of a directory
 * that holds all the files of the project, or all of those outside it.
 * @typedef {object} MapBox
 * @property {string} key
 * @property {"dir" | "fold" | "more" | "file"} kind
 * @property {number} x
 * @property {number} y
 * @property {number} w
 * @property {number} h
 * @property {string} name
 * @property {string} path
 * @property {Tally} tally
 * @property {ReviewFile | null} file
 * @property {readonly string[]} paths
 * @property {boolean} outside
 * @property {boolean} top
 */

/**
 * A box chosen, whose files the list shows alone: its key, what it is
 * said as, and whether a file is among those it holds, a file changed
 * since under a directory chosen too
 * @typedef {{ key: string, said: string, has: (file: ReviewFile) => boolean }} Chosen
 */

// What the boxes are drawn within, in pixels: the head of a directory
// that names it, the room left around what it holds, the gap between
// two boxes, the least a directory needs to show what it holds, and the
// least area a box is drawn at among others, the smaller together
const ROOM = Object.freeze({ head: 16, pad: 2, gap: 1, openWide: 56, openHigh: 38, least: 144 });
// The least room a box has for its name, and for its lines under it
const LABEL = Object.freeze({ wide: 26, high: 13, linesWide: 44, linesHigh: 27 });
// How high the map is drawn, by its width, within bounds: across the page,
// and in a column of it
const HEIGHT = Object.freeze({
  across: { share: 0.2, least: 180, most: 240 },
  column: { share: 0.75, least: 180, most: 320 },
});
// The width the map is drawn at before it is measured
const FIRST_WIDTH = 600;
// Of the lines changed in all, the share each file has at least, all of
// them together no more than a quarter of the map: a file of no line
// changed, or of a few among many, still shows
const FLOOR_PARTS = 4;
// The least share of the map the files outside the project take, beside
// those of the project, however few lines changed in them: they are what
// the map is there to show too
const OUTSIDE_LEAST = 0.1;
// Where the tooltip goes above the pointer rather than under it, past
// this share of the height of the map
const ABOVE_AT = 0.55;

/**
 * How much of what changed in a box was added against removed, in five
 * steps, none where no line was
 * @param {{ added: number, removed: number }} tally
 * @returns {"added" | "mostly-added" | "even" | "mostly-removed" | "removed" | "none"}
 */
export function changeTone({ added, removed }) {
  const lines = added + removed;
  if (!(lines > 0)) return "none";
  const share = added / lines;
  if (share >= 0.9) return "added";
  if (share >= 0.6) return "mostly-added";
  if (share > 0.4) return "even";
  if (share > 0.1) return "mostly-removed";
  return "removed";
}

/**
 * How many of the leading parts of some paths, split at each slash, all
 * of their directories have in common
 * @param {readonly (readonly string[])[]} parts
 */
export function commonParts(parts) {
  const first = parts[0];
  if (!first) return 0;
  let common = first.length - 1;
  for (const path of parts) {
    let at = 0;
    while (at < common && at < path.length - 1 && path[at] === first[at]) at += 1;
    common = at;
  }
  return Math.max(0, common);
}

/** @returns {Tally} */
const noTally = () => ({ files: 0, calls: 0, added: 0, removed: 0, failed: 0, last: 0 });

/**
 * What two tallies come to
 * @param {Tally} one
 * @param {Tally} other
 * @returns {Tally}
 */
const summed = (one, other) => ({
  files: one.files + other.files,
  calls: one.calls + other.calls,
  added: one.added + other.added,
  removed: one.removed + other.removed,
  failed: one.failed + other.failed,
  last: Math.max(one.last, other.last),
});

/**
 * A file as the map holds it, weighed by the lines changed in it, floor
 * the least
 * @param {ReviewFile} file
 * @param {string} name
 * @param {number} floor
 * @returns {Branch}
 */
function fileBranch(file, name, floor) {
  const lines = file.added + file.removed;
  return {
    name,
    path: file.path,
    file,
    children: [],
    weight: Math.max(lines, floor) || 1,
    tally: {
      files: 1,
      calls: file.changes,
      added: file.added,
      removed: file.removed,
      failed: file.failed,
      last: file.last,
    },
  };
}

/**
 * @param {string} name
 * @param {string} path
 * @returns {Branch}
 */
const dirBranch = (name, path) => ({
  name,
  path,
  file: null,
  children: [],
  weight: 0,
  tally: noTally(),
});

/**
 * A directory with what it holds summed and the largest first, each run
 * of directories holding one directory alone as one (src/app), and of
 * the one at the top its whole path as its name
 * @param {Branch} branch
 * @param {boolean} top
 * @returns {Branch}
 */
function settled(branch, top) {
  let at = branch;
  while (at.children.length === 1 && at.children[0] && !at.children[0].file) {
    const only = at.children[0];
    at = { ...only, name: top ? only.path : `${at.name}/${only.name}` };
  }
  const children = at.children
    .map((child) => (child.file ? child : settled(child, false)))
    .sort((one, other) => other.weight - one.weight);
  return {
    ...at,
    children,
    weight: children.reduce((all, child) => all + child.weight, 0),
    tally: children.reduce((all, child) => summed(all, child.tally), noTally()),
  };
}

/**
 * Some files as a tree of their directories, from the one they all are
 * in, each weighed with floor the least
 * @param {readonly ReviewFile[]} files
 * @param {number} floor
 */
function branchOf(files, floor) {
  const parts = files.map((file) => file.path.split("/"));
  const common = commonParts(parts);
  const base = parts[0]?.slice(0, common).join("/") ?? "";
  const rootPath = base || (files[0]?.path.startsWith("/") ? "/" : ".");
  const root = dirBranch(rootPath, rootPath);
  /** @type {Map<string, Branch>} */
  const dirs = new Map([[rootPath, root]]);
  files.forEach((file, at) => {
    const rest = (parts[at] ?? []).slice(common);
    let dir = root;
    for (const name of rest.slice(0, -1)) {
      const path = dir.path === "/" ? `/${name}` : `${dir.path}/${name}`;
      let next = dirs.get(path);
      if (!next) {
        next = dirBranch(name, path);
        dirs.set(path, next);
        dir.children.push(next);
      }
      dir = next;
    }
    dir.children.push(fileBranch(file, rest.at(-1) || file.path, floor));
  });
  return settled(root, true);
}

/**
 * The files a conversation changed as a tree of their directories: those
 * of the project from the directory they all are in, and those outside
 * it from theirs, side by side, these weighed as OUTSIDE_LEAST of all at
 * least, none of no file. Each file weighed by the lines changed in it,
 * with a floor, see FLOOR_PARTS.
 * @param {readonly ReviewFile[]} files
 * @returns {Branch | null}
 */
export function fileTree(files) {
  const lines = files.reduce((all, file) => all + file.added + file.removed, 0);
  const floor = files.length ? lines / (FLOOR_PARTS * files.length) : 0;
  const inside = files.filter((file) => !file.outside);
  const away = files.filter((file) => file.outside);
  const groups = [
    ...(inside.length ? [branchOf(inside, floor)] : []),
    ...(away.length ? [{ ...branchOf(away, floor), outside: true }] : []),
  ];
  const [own, outside] = groups;
  if (!own || !outside) return own ?? null;
  const least = (own.weight * OUTSIDE_LEAST) / (1 - OUTSIDE_LEAST);
  const children = [own, { ...outside, weight: Math.max(outside.weight, least) }].sort(
    (one, other) => other.weight - one.weight,
  );
  return {
    ...dirBranch("", ""),
    children,
    weight: children.reduce((all, child) => all + child.weight, 0),
    tally: children.reduce((all, child) => summed(all, child.tally), noTally()),
  };
}

/**
 * The worst of the sides of the boxes of a row, the longer over the
 * shorter, of boxes of these areas along a side so long
 * @param {number} sum
 * @param {number} least
 * @param {number} most
 * @param {number} side
 */
function worstSides(sum, least, most, side) {
  if (!(least > 0) || !(side > 0)) return Infinity;
  const square = sum * sum;
  const along = side * side;
  return Math.max((along * most) / square, square / (along * least));
}

/**
 * @typedef {{ x: number, y: number, w: number, h: number }} Rect
 */

/**
 * Boxes for some values within a rectangle, each as large as its share of
 * them, as near to squares as rows of them along the shorter side get
 * (Bruls, Huizing and van Wijk's squarified treemaps): the largest first,
 * each row taking boxes while they make its worst box less long. In the
 * order the values are given.
 * @param {readonly number[]} values
 * @param {Rect} rect
 * @returns {Rect[]}
 */
export function squarify(values, rect) {
  /** @type {Rect[]} */
  const out = values.map(() => ({ x: rect.x, y: rect.y, w: 0, h: 0 }));
  const total = values.reduce((all, value) => all + Math.max(0, value), 0);
  if (!(total > 0) || !(rect.w > 0) || !(rect.h > 0)) return out;
  const scale = (rect.w * rect.h) / total;
  const order = values.map((_, at) => at).sort((one, other) => values[other] - values[one]);
  /** @param {number} at */
  const areaOf = (at) => Math.max(0, values[order[at] ?? 0] ?? 0) * scale;
  let { x, y, w, h } = rect;
  let from = 0;
  while (from < order.length) {
    const side = Math.min(w, h);
    let sum = areaOf(from);
    let least = sum;
    let most = sum;
    let worst = worstSides(sum, least, most, side);
    let to = from + 1;
    while (to < order.length) {
      const area = areaOf(to);
      const next = worstSides(sum + area, Math.min(least, area), Math.max(most, area), side);
      if (next > worst) break;
      sum += area;
      least = Math.min(least, area);
      most = Math.max(most, area);
      worst = next;
      to += 1;
    }
    // The row along the shorter side: down the left of a wide rectangle,
    // along the top of a high one
    const across = w >= h;
    const thick = across ? (h > 0 ? sum / h : 0) : w > 0 ? sum / w : 0;
    let along = across ? y : x;
    for (let at = from; at < to; at += 1) {
      const length = thick > 0 ? areaOf(at) / thick : 0;
      out[order[at] ?? 0] = across
        ? { x, y: along, w: thick, h: length }
        : { x: along, y, w: length, h: thick };
      along += length;
    }
    if (across) {
      x += thick;
      w = Math.max(0, w - thick);
    } else {
      y += thick;
      h = Math.max(0, h - thick);
    }
    from = to;
  }
  return out;
}

/**
 * The files a branch holds, by their paths
 * @param {Branch} branch
 * @returns {string[]}
 */
function pathsOf(branch) {
  return branch.file ? [branch.file.path] : branch.children.flatMap(pathsOf);
}

/**
 * What a directory holds as it is drawn within a rectangle: its files
 * and directories, those whose boxes would be smaller than ROOM.least
 * together as one, when they are more than one
 * @param {Branch} branch
 * @param {Rect} inner
 * @returns {{ branch: Branch, more: boolean }[]}
 */
function drawnOf(branch, inner) {
  const weight = branch.children.reduce((all, child) => all + child.weight, 0);
  const scale = weight > 0 ? (inner.w * inner.h) / weight : 0;
  const small = branch.children.filter((child) => child.weight * scale < ROOM.least);
  if (small.length < 2) return branch.children.map((child) => ({ branch: child, more: false }));
  const kept = branch.children.filter((child) => child.weight * scale >= ROOM.least);
  /** @type {Branch} */
  const more = {
    name: `+${small.reduce((all, child) => all + child.tally.files, 0)}`,
    path: branch.path,
    file: null,
    children: small,
    weight: small.reduce((all, child) => all + child.weight, 0),
    tally: small.reduce((all, child) => summed(all, child.tally), noTally()),
  };
  return [
    ...kept.map((child) => ({ branch: child, more: false })),
    { branch: more, more: true },
  ].sort((one, other) => other.branch.weight - one.branch.weight);
}

/**
 * A box drawn of a branch, in whole pixels, a gap to its right and under
 * it
 * @param {MapBox["kind"]} kind
 * @param {Branch} branch
 * @param {Rect} rect
 * @param {boolean} outside
 * @param {boolean} top
 * @returns {MapBox}
 */
function boxOf(kind, branch, rect, outside, top) {
  const x = Math.round(rect.x);
  const y = Math.round(rect.y);
  const tag = kind === "file" ? "f" : kind === "more" ? "m" : "d";
  return {
    key: `${tag}${outside ? "o" : ""}:${branch.path}`,
    kind,
    x,
    y,
    w: Math.max(0, Math.round(rect.x + rect.w) - x - ROOM.gap),
    h: Math.max(0, Math.round(rect.y + rect.h) - y - ROOM.gap),
    name: branch.name,
    path: branch.path,
    tally: branch.tally,
    file: branch.file,
    paths: pathsOf(branch),
    outside,
    top,
  };
}

/**
 * The boxes of a branch within a rectangle, see the module, each
 * directory before what it holds
 * @param {Branch} branch
 * @param {Rect} rect
 * @param {MapBox[]} boxes
 * @param {boolean} outside
 * @param {boolean} top
 */
function lay(branch, rect, boxes, outside, top) {
  const away = outside || branch.outside === true;
  if (branch.file) {
    boxes.push(boxOf("file", branch, rect, away, false));
    return;
  }
  // The box of none, which holds the project's and the others side by side
  const bare = branch.name === "";
  if (!bare && (rect.w < ROOM.openWide || rect.h < ROOM.openHigh)) {
    boxes.push(boxOf("fold", branch, rect, away, top));
    return;
  }
  const inner = bare
    ? rect
    : {
        x: rect.x + ROOM.pad,
        y: rect.y + ROOM.head,
        w: Math.max(0, rect.w - 2 * ROOM.pad - ROOM.gap),
        h: Math.max(0, rect.h - ROOM.head - ROOM.pad - ROOM.gap),
      };
  if (!bare) boxes.push(boxOf("dir", branch, rect, away, top));
  const drawn = drawnOf(branch, inner);
  const rects = squarify(
    drawn.map((one) => one.branch.weight),
    inner,
  );
  drawn.forEach((one, at) => {
    const within = rects[at] ?? inner;
    if (one.more) boxes.push(boxOf("more", one.branch, within, away, false));
    else lay(one.branch, within, boxes, away, bare);
  });
}

/**
 * The boxes of the map of a tree of files within so many pixels, each
 * directory before what it holds, none of no tree
 * @param {Branch | null} tree
 * @param {number} width
 * @param {number} height
 * @returns {MapBox[]}
 */
export function mapLayout(tree, width, height) {
  /** @type {MapBox[]} */
  const boxes = [];
  if (tree) lay(tree, { x: 0, y: 0, w: width, h: height }, boxes, false, true);
  return boxes;
}

/**
 * How high the map is drawn at a width
 * @param {number} width
 * @param {boolean} [column] Whether it is in a column of the page
 */
export function mapHeight(width, column = false) {
  const { share, least, most } = column ? HEIGHT.column : HEIGHT.across;
  return Math.min(most, Math.max(least, Math.round(width * share)));
}

/**
 * Whether a path is under a directory
 * @param {string} path
 * @param {string} dir
 */
const under = (path, dir) => path.startsWith(dir === "/" ? "/" : `${dir}/`);

/**
 * A box as chosen, see Chosen: of a directory, a file changed under it
 * since is among those it holds too
 * @param {MapBox} box
 * @returns {Chosen}
 */
export function choiceOf(box) {
  const held = new Set(box.paths);
  const dir = box.kind === "dir" || box.kind === "fold";
  return {
    key: box.key,
    said: boxSaid(box),
    has: (file) =>
      held.has(file.path) || (dir && file.outside === box.outside && under(file.path, box.path)),
  };
}

/**
 * What a box is, in a few words: a file by its path, a directory by its
 * path with a slash, files together by how many and where
 * @param {MapBox} box
 */
export function boxSaid(box) {
  if (box.kind === "file") return box.path;
  if (box.kind === "more") return `${fmt.plural(box.tally.files, "small file")} in ${box.path}`;
  return box.path === "/" ? "/" : `${box.path}/`;
}

/**
 * What the box of a directory too small for what it holds is named: the
 * outside of the project as that, another by its name and a slash
 * @param {MapBox} box
 */
const foldName = (box) =>
  box.top && box.outside ? "outside" : box.path === "/" ? "/" : `${box.name}/`;

/**
 * What a box says in it, as far as there is room: a directory its name
 * in its head, the outside of the project said; one folded or files
 * together how many files; a file its name, then its lines and failures
 * @param {{ box: MapBox }} props
 */
function BoxLabel({ box }) {
  const { tally } = box;
  if (box.kind === "dir")
    return h(
      "span",
      { class: "treemap__head" },
      box.path === "/" || box.top ? box.name : `${box.name}/`,
      box.top && box.outside ? h("span", { class: "treemap__away" }, " outside the project") : null,
    );
  if (box.w < LABEL.wide || box.h < LABEL.high) return null;
  const lines = box.w >= LABEL.linesWide && box.h >= LABEL.linesHigh;
  if (box.kind === "file")
    return [
      h("span", { class: "treemap__name" }, box.name),
      lines
        ? h(
            "span",
            { class: "treemap__lines" },
            fmt.linesSaid(tally),
            tally.failed ? ` ${fmt.count(tally.failed)} failed` : null,
          )
        : null,
    ];
  return [
    h("span", { class: "treemap__name" }, box.kind === "fold" ? foldName(box) : box.name),
    lines ? h("span", { class: "treemap__lines" }, fmt.plural(tally.files, "file")) : null,
  ];
}

/**
 * What the tooltip says of a box: what it is, then its calls, lines,
 * failures and when it was last changed
 * @param {{ box: MapBox }} props
 */
function BoxTip({ box }) {
  const { tally } = box;
  /** @param {string} label @param {import("preact").ComponentChildren} value @param {string} [className] */
  const row = (label, value, className) =>
    h(
      "div",
      { class: cx("tooltip__row", className) },
      h("span", null, label),
      h("span", null),
      h("span", { class: "tooltip__value" }, value),
    );
  return [
    h("div", { class: "tooltip__title treemap__tip-path" }, boxSaid(box)),
    box.kind === "file" ? null : row("files", fmt.count(tally.files)),
    row("calls", fmt.count(tally.calls)),
    row(
      "lines",
      h(
        "span",
        null,
        h("span", { class: "text-good" }, `+${fmt.count(tally.added)}`),
        tally.removed
          ? [" ", h("span", { class: "text-critical" }, `-${fmt.count(tally.removed)}`)]
          : null,
      ),
    ),
    tally.failed ? row("failed", fmt.count(tally.failed), "treemap__tip-failed") : null,
    tally.last ? row("last", fmt.time(tally.last), "tooltip__row--muted") : null,
    box.outside ? h("div", { class: "treemap__tip-away" }, "outside the project") : null,
  ];
}

/**
 * The swatches that say what the colours and the marks of the map are
 */
function MapLegend() {
  /** @param {string} which @param {string} label */
  const item = (which, label) =>
    h(
      "span",
      { class: "legend-item" },
      h("span", { class: `treemap-swatch treemap-swatch--${which}`, "aria-hidden": "true" }),
      label,
    );
  return [
    item("added", "added"),
    item("even", "both"),
    item("removed", "removed"),
    item("outside", "outside"),
    item("failed", "failed"),
  ];
}

/**
 * Where the pointer or the arrow keys are on the map: the key of the box
 * and the place said of it
 * @typedef {{ key: string, x: number, y: number }} Pointed
 */

/**
 * The files a conversation changed as a map, see the module, each box
 * sized by the lines changed in it. chosen: the key of the box whose files
 * the list shows alone, none for all; onChoose told of a box chosen by a
 * click or Enter, and of none by Escape or a click on it again. column:
 * whether it is in a column of the page, higher for its width.
 * @param {{ files: readonly ReviewFile[], chosen: string | null, onChoose: (box: MapBox | null) => void, column?: boolean }} props
 */
export function FilesMap({ files, chosen, onChoose, column = false }) {
  const body = useRef(/** @type {HTMLDivElement | null} */ (null));
  const width = useWidth(body) || FIRST_WIDTH;
  const height = mapHeight(width, column);
  const tree = useMemo(() => fileTree(files), [files]);
  const boxes = useMemo(() => mapLayout(tree, width, height), [tree, width, height]);
  const [pointed, setPointed] = useState(/** @type {Pointed | null} */ (null));
  const box = pointed ? boxes.find((one) => one.key === pointed.key) : undefined;

  useEffect(() => {
    if (pointed && !box) setPointed(null);
  }, [pointed, box]);

  /** @param {EventTarget | null} target */
  const boxAt = (target) => {
    const key = /** @type {Element | null} */ (target)
      ?.closest?.("[data-box]")
      ?.getAttribute("data-box");
    return key ? (boxes.find((one) => one.key === key) ?? null) : null;
  };
  /** @param {MapBox} one */
  const choose = (one) => onChoose(one.key === chosen ? null : one);
  /** @param {MapBox} one */
  const pointAt = (one) =>
    setPointed({ key: one.key, x: one.x + one.w / 2, y: one.y + Math.min(one.h, ROOM.head) });

  /** @param {PointerEvent} event */
  const onPointerMove = (event) => {
    const one = boxAt(event.target);
    const frame = body.current?.getBoundingClientRect();
    if (!one || !frame) {
      setPointed(null);
      return;
    }
    setPointed({ key: one.key, x: event.clientX - frame.left, y: event.clientY - frame.top });
  };
  /** @param {MouseEvent} event */
  const onClick = (event) => {
    const one = boxAt(event.target);
    if (one) choose(one);
  };
  /** @param {KeyboardEvent} event */
  const onKeyDown = (event) => {
    if (event.key === "Escape") {
      if (pointed) setPointed(null);
      else if (chosen) onChoose(null);
      return;
    }
    if ((event.key === "Enter" || event.key === " ") && box) {
      event.preventDefault();
      choose(box);
      return;
    }
    const step = keyStep(event.key);
    if (step === null || !boxes.length) return;
    event.preventDefault();
    const at = box ? boxes.indexOf(box) : -1;
    const next = boxes[stepped(boxes.length, at, step)];
    if (next) pointAt(next);
  };

  const all = tree?.tally ?? noTally();
  const title = `files changed, ${fmt.linesSaid(all)} in ${fmt.plural(all.files, "file")}`;
  const above = pointed !== null && pointed.y > height * ABOVE_AT;
  return h(
    "figure",
    { class: "chart treemap", "aria-label": title },
    h(
      "figcaption",
      { class: "chart__head" },
      h("span", { class: "chart__title" }, title),
      h("div", { class: "chart__legend" }, h(MapLegend, null)),
    ),
    h(
      "div",
      {
        ref: body,
        class: "treemap__plot",
        style: { height: `${height}px` },
        tabIndex: 0,
        "aria-label": `${title}: the arrow keys go from box to box, Enter shows the files of one alone in the list`,
        onPointerMove,
        onPointerLeave: () => setPointed(null),
        onClick,
        onKeyDown,
        onBlur: () => setPointed(null),
      },
      h(
        "div",
        { class: "treemap__boxes", "aria-hidden": "true" },
        boxes.map((one) =>
          h(
            "div",
            {
              key: one.key,
              "data-box": one.key,
              class: cx(
                "treemap__box",
                `treemap__box--${one.kind}`,
                one.kind !== "dir" && `treemap__box--${changeTone(one.tally)}`,
                one.outside && (one.kind !== "dir" || one.top) && "treemap__box--outside",
                one.kind !== "dir" && one.tally.failed > 0 && "treemap__box--failed",
                one.key === chosen && "treemap__box--chosen",
                one.key === pointed?.key && "treemap__box--pointed",
              ),
              style: {
                left: `${one.x}px`,
                top: `${one.y}px`,
                width: `${one.w}px`,
                height: `${one.h}px`,
              },
            },
            h(BoxLabel, { box: one }),
          ),
        ),
      ),
      h(
        Tooltip,
        {
          x: box && pointed ? pointed.x : null,
          width,
          top: pointed ? pointed.y : undefined,
          className: cx("treemap__tip", above && "treemap__tip--above"),
        },
        box ? h(BoxTip, { box }) : null,
      ),
    ),
  );
}
