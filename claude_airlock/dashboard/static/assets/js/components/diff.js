// A diff as it is reviewed: the hunks of a file, each line with its
// number on both sides, in the colours of its language (see code.js),
// and of a line in the place of another the words that changed. Drawn in
// one column, or in two, the file as it was beside what it became. The
// numbers and signs are the page's, not text of it: what is copied is the
// lines alone.

import { h } from "preact";
import { useMemo, useRef } from "preact/hooks";
import { pickedLines } from "../comments.js";
import { cx } from "../dom.js";
import { unseenShown } from "../format.js";
import { memo } from "../hooks.js";
import { changedWords, familyOf, markedPieces, openBefore, piecesOf } from "./code.js";

/** @import { ComponentChildren } from "preact" */
/** @import { Picked } from "../comments.js" */
/** @import { Left, Piece, Span } from "./code.js" */
/** @import { ReviewHunk, ReviewPart } from "../types" */

/**
 * A line of a diff to draw: what it is, its number on each side, none
 * where it is on the other one alone or not known, its pieces, and where
 * it is in the hunk
 * @typedef {object} DiffRow
 * @property {number} at
 * @property {"same" | "added" | "removed"} kind
 * @property {number | null} old
 * @property {number | null} now
 * @property {(Piece & { marked: boolean })[]} pieces
 */

/** @type {Record<string, DiffRow["kind"]>} */
const KINDS = { " ": "same", "+": "added", "-": "removed" };
// How many lines removed and added next to each other are paired, past
// which each is as it is
const MOST_PAIRED = 200;
// Of the lines added after the one paired last, how many a line removed
// is looked for among
const LOOKED_AHEAD = 12;

/**
 * Of lines removed and those added in their place, which became which, in
 * order, with the words that changed
 * @param {readonly string[]} removed
 * @param {readonly string[]} added
 * @returns {{ at: number, to: number, old: Span[], now: Span[] }[]}
 */
export function pairedLines(removed, added) {
  if (removed.length > MOST_PAIRED || added.length > MOST_PAIRED) return [];
  const pairs = [];
  let next = 0;
  for (const [at, line] of removed.entries()) {
    for (let to = next; to < Math.min(added.length, next + LOOKED_AHEAD); to += 1) {
      const words = changedWords(line, added[to] ?? "");
      if (!words) continue;
      pairs.push({ at, to, ...words });
      next = to + 1;
      break;
    }
  }
  return pairs;
}

/**
 * The runs of a hunk's lines: those the same, and those removed with
 * those added after them, by where each is in it
 * @param {readonly string[]} lines
 * @returns {{ same: number[], removed: number[], added: number[] }[]}
 */
function runsOf(lines) {
  /** @type {{ same: number[], removed: number[], added: number[] }[]} */
  const runs = [];
  /** @type {string} */
  let last = "";
  for (const [at, line] of lines.entries()) {
    const sign = line[0] ?? " ";
    let run = runs.at(-1);
    const changes = last === "+" || last === "-";
    if (!run || (sign === " ") === changes || (sign === "-" && last === "+")) {
      run = { same: [], removed: [], added: [] };
      runs.push(run);
    }
    if (sign === "-") run.removed.push(at);
    else if (sign === "+") run.added.push(at);
    else run.same.push(at);
    last = sign;
  }
  return runs;
}

/**
 * A hunk as it is drawn: its lines in one column, and in two, each row
 * the line on the old side and on the new one, those that became one
 * another next to each other
 * @param {Pick<ReviewHunk, "old" | "new" | "lines">} hunk
 * @param {string} path Of its file, for its language
 * @returns {{ rows: DiffRow[], sides: [DiffRow | null, DiffRow | null][] }}
 */
export function drawnHunk(hunk, path) {
  const { lines } = hunk;
  const family = familyOf(path);
  const texts = lines.map((line) => unseenShown(line.slice(1)));
  const runs = runsOf(lines);
  /** @type {Map<number, Span[]>} */
  const words = new Map();
  /** @type {[number | null, number | null][]} */
  const beside = [];
  for (const { same, removed, added } of runs) {
    for (const at of same) beside.push([at, at]);
    const pairs = pairedLines(
      removed.map((at) => texts[at] ?? ""),
      added.map((at) => texts[at] ?? ""),
    );
    let left = 0;
    let right = 0;
    for (const pair of [...pairs, { at: removed.length, to: added.length, old: [], now: [] }]) {
      while (left < pair.at || right < pair.to) {
        beside.push([
          left < pair.at ? (removed[left++] ?? null) : null,
          right < pair.to ? (added[right++] ?? null) : null,
        ]);
      }
      const [was, is] = [removed[pair.at], added[pair.to]];
      if (was === undefined || is === undefined) continue;
      words.set(was, pair.old);
      words.set(is, pair.now);
      beside.push([was, is]);
      left += 1;
      right += 1;
    }
  }

  const before = openBefore(texts, family);
  /** @type {{ old: Left, now: Left }} */
  const open = { old: before, now: before };
  let old = hunk.old;
  let now = hunk.new;
  const rows = lines.map((line, at) => {
    const kind = KINDS[line[0] ?? " "] ?? "same";
    const read = piecesOf(texts[at] ?? "", family, kind === "removed" ? open.old : open.now);
    if (kind !== "added") open.old = read.left;
    if (kind !== "removed") open.now = read.left;
    /** @type {DiffRow} */
    const row = {
      at,
      kind,
      old: kind === "added" ? null : old,
      now: kind === "removed" ? null : now,
      pieces: markedPieces(read.pieces, words.get(at) ?? []),
    };
    if (old !== null && kind !== "added") old += 1;
    if (now !== null && kind !== "removed") now += 1;
    return row;
  });
  /** @param {number | null} at */
  const rowAt = (at) => (at === null ? null : (rows[at] ?? null));
  return { rows, sides: beside.map(([was, is]) => [rowAt(was), rowAt(is)]) };
}

/**
 * The pieces of a line, each in the colour of what it is
 * @param {{ pieces: readonly (Piece & { marked?: boolean })[] }} props
 */
export function CodePieces({ pieces }) {
  return pieces.map(({ text, kind, marked = false }) =>
    kind || marked
      ? h(
          "span",
          { class: cx(kind && `code--${kind}`, marked && "code--changed") || undefined },
          text,
        )
      : text,
  );
}

/**
 * The number of a line on a side, which picks it: a number is drawn and
 * not text, and the lines of a hunk are picked from the keyboard by the
 * button of its head
 * @param {{ at: number | null }} props
 */
const LineNumber = ({ at }) =>
  h("span", { class: "dline__n", "data-n": at === null ? "" : String(at), "aria-hidden": "true" });

/**
 * A line of a diff, of one side of it in two columns, nothing where the
 * other side alone has one. picked: whether it is among those picked.
 * @param {{ row: DiffRow | null, side?: "old" | "now", picked?: boolean }} props
 */
function Line({ row, side, picked = false }) {
  if (!row) return h("div", { class: "dline dline--none" });
  return h(
    "div",
    {
      class: cx("dline", `dline--${row.kind}`, picked && "dline--picked"),
      "data-at": String(row.at),
      "data-side": side,
    },
    side
      ? h(LineNumber, { at: row[side] })
      : [h(LineNumber, { at: row.old }), h(LineNumber, { at: row.now })],
    h("code", { class: "dline__code" }, h(CodePieces, { pieces: row.pieces }), "\n"),
  );
}

/**
 * How many lines of a hunk are on each side
 * @param {readonly string[]} lines
 */
function lengthsOf(lines) {
  const added = lines.filter((line) => line.startsWith("+")).length;
  const removed = lines.filter((line) => line.startsWith("-")).length;
  return { old: lines.length - added, now: lines.length - removed };
}

/**
 * Where a hunk is in its file, as a diff says it
 * @param {Pick<ReviewHunk, "old" | "new" | "lines">} hunk
 */
export function hunkSaid(hunk) {
  if (hunk.old === null || hunk.new === null) return "@@ line not known @@";
  const { old, now } = lengthsOf(hunk.lines);
  // A side that holds no line is at the one before it
  return `@@ -${old ? hunk.old : hunk.old - 1},${old} +${now ? hunk.new : hunk.new - 1},${now} @@`;
}

/**
 * The line of a hunk an element is of the number of, or of any part of
 * where any is asked for, and the column it is in
 * @param {EventTarget | Element | null} target
 * @param {boolean} [any]
 * @returns {{ at: number, side: Picked["side"], on: Element } | null}
 */
function lineAt(target, any = false) {
  if (!(target instanceof Element) || !(any || target.closest(".dline__n"))) return null;
  const line = target.closest("[data-at]");
  if (!(line instanceof HTMLElement)) return null;
  const { at, side } = line.dataset;
  return { at: Number(at), side: side === "old" || side === "now" ? side : null, on: line };
}

/**
 * What the lines of a hunk are picked with: a press on the number of one,
 * dragged over others by a mouse, or on another with shift. By a finger,
 * which scrolls as it is dragged, a tap on one, then on the last of them
 * while nothing is written yet (more).
 * @param {Picked | null} picked
 * @param {boolean} more
 * @param {(picked: Picked, done: boolean) => void} onPick done: whether
 *   the last of them is picked too
 */
export function usePicking(picked, more, onPick) {
  const from = useRef(/** @type {{ at: number, side: Picked["side"] } | null} */ (null));
  /** @param {PointerEvent} event @param {boolean} done */
  const pick = (event, done) => {
    const start = from.current;
    const over = lineAt(document.elementFromPoint(event.clientX, event.clientY), true);
    const box = /** @type {Element} */ (event.currentTarget);
    if (!start) return;
    const inside = over && over.side === start.side && box.contains(over.on);
    onPick(
      { side: start.side, from: start.at, to: inside ? over.at : (picked?.to ?? start.at) },
      done,
    );
  };
  return {
    onPointerDown: (/** @type {PointerEvent} */ event) => {
      const line = event.button === 0 ? lineAt(event.target) : null;
      if (!line) return;
      const goesOn =
        picked &&
        picked.side === line.side &&
        (event.shiftKey || (event.pointerType !== "mouse" && more));
      if (event.pointerType === "mouse") event.preventDefault();
      if (goesOn) {
        onPick({ ...picked, to: line.at }, true);
        return;
      }
      from.current = line;
      if (event.pointerType === "mouse") {
        /** @type {Element} */ (event.currentTarget).setPointerCapture(event.pointerId);
        onPick({ side: line.side, from: line.at, to: line.at }, false);
      }
    },
    onPointerMove: (/** @type {PointerEvent} */ event) => {
      if (from.current && event.pointerType === "mouse") pick(event, false);
    },
    onPointerUp: (/** @type {PointerEvent} */ event) => {
      if (from.current) pick(event, true);
      from.current = null;
    },
    onPointerCancel: () => {
      from.current = null;
    },
  };
}

/**
 * A hunk: where it is in the file, what is said of it beside that, and
 * its lines. picked: those of them picked, more: whether others can be
 * added to them, see usePicking. under: what is shown under a line, by
 * where it is in the hunk.
 * @param {{ hunk: ReviewHunk, path: string, split: boolean, picked: Picked | null, more: boolean, onPick: (picked: Picked, done: boolean) => void, under: ReadonlyMap<number, ComponentChildren> | undefined, children?: ComponentChildren }} props
 */
function Hunk({ hunk, path, split, picked, more, onPick, under, children }) {
  const { rows, sides } = useMemo(() => drawnHunk(hunk, path), [hunk, path]);
  const taken = useMemo(
    () => new Set(picked ? pickedLines(hunk.lines, picked) : []),
    [hunk, picked],
  );
  const picking = usePicking(picked, more, onPick);
  /** @param {(DiffRow | null)[]} drawn */
  const after = (...drawn) => {
    const held = new Set(drawn.map((row) => row?.at));
    return [...held].map((at) => {
      const said = at === undefined ? undefined : under?.get(at);
      return said ? h("div", { key: `under-${at}`, class: "dunder" }, said) : null;
    });
  };
  // From its first line changed to its last, for the keyboard
  const whole = () => {
    const changed = hunk.lines.flatMap((line, at) => (line.startsWith(" ") ? [] : [at]));
    onPick({ side: null, from: changed[0] ?? 0, to: changed.at(-1) ?? 0 }, true);
  };
  return h(
    "div",
    { class: "dhunk" },
    h(
      "div",
      { class: "dhunk__head" },
      h(
        "span",
        {
          class: "dhunk__at",
          title: hunk.new === null ? "The call did not say where in the file it is" : undefined,
        },
        hunkSaid(hunk),
      ),
      children,
      h(
        "button",
        {
          class: "dhunk__comment",
          type: "button",
          title:
            "Comment on these lines. On some of them alone, press the number of one, or drag over those of several",
          onClick: whole,
        },
        "comment",
      ),
    ),
    h(
      "div",
      { class: "dhunk__lines", ...picking },
      split
        ? sides.map(([was, is], at) => [
            h(
              "div",
              { key: at, class: "dpair" },
              h(Line, { row: was, side: "old", picked: isTaken(was, "old") }),
              h(Line, { row: is, side: "now", picked: isTaken(is, "now") }),
            ),
            after(was, is),
          ])
        : rows.map((row, at) => [h(Line, { key: at, row, picked: taken.has(row.at) }), after(row)]),
    ),
  );

  /**
   * @param {DiffRow | null} row
   * @param {"old" | "now"} side
   */
  function isTaken(row, side) {
    return row !== null && taken.has(row.at) && (picked?.side ?? side) === side;
  }
}

/**
 * The key a hunk is known by among those of a diff
 * @param {number} part
 * @param {number} hunk
 */
export const hunkKey = (part, hunk) => `${part}.${hunk}`;

/**
 * The digits of the longest line number of some parts
 * @param {readonly ReviewPart[]} parts
 */
const digitsOf = (parts) =>
  Math.max(
    2,
    ...parts.flatMap((part) =>
      part.hunks.map(
        (hunk) => String(Math.max(hunk.old ?? 0, hunk.new ?? 0) + hunk.lines.length).length,
      ),
    ),
  );

/**
 * The lines picked of a diff: the hunk they are in, by its key
 * @typedef {{ hunk: string, picked: Picked }} DiffPicked
 */

/**
 * The diff of a file, a part after another. noteOf: what is said over a
 * part, by its place. saidOf: what is said beside where a hunk is, given
 * the one before it in its part. chosen: the lines picked, more: whether
 * a tap adds to them, onPick told of others. under: what is shown under
 * the lines of each hunk, by its key.
 * @param {{ parts: readonly ReviewPart[], path: string, split: boolean, noteOf: (at: number) => ComponentChildren, saidOf: (hunk: ReviewHunk, before: ReviewHunk | undefined) => ComponentChildren, chosen: DiffPicked | null, more: boolean, onPick: (chosen: DiffPicked, done: boolean) => void, under: ReadonlyMap<string, ReadonlyMap<number, ComponentChildren>> }} props
 */
function DiffDrawn({ parts, path, split, noteOf, saidOf, chosen, more, onPick, under }) {
  return h(
    "div",
    { class: cx("fdiff", split && "fdiff--split"), style: { "--digits": String(digitsOf(parts)) } },
    parts.map((part, at) => [
      noteOf(at),
      part.hunks.map((hunk, index) => {
        const key = hunkKey(at, index);
        return h(
          Hunk,
          {
            key,
            hunk,
            path,
            split,
            picked: chosen?.hunk === key ? chosen.picked : null,
            more,
            onPick: (picked, done) => onPick({ hunk: key, picked }, done),
            under: under.get(key),
          },
          saidOf(hunk, part.hunks[index - 1]),
        );
      }),
    ]),
  );
}

// Drawn again only as what it is of changes, see memo
export const Diff = memo(DiffDrawn);
