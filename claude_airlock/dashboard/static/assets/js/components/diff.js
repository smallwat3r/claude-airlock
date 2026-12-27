// A diff as it is reviewed: the hunks of a file, each line with its
// number on both sides, in the colours of its language (see code.js),
// and of a line in the place of another the words that changed. Drawn in
// one column, or in two, the file as it was beside what it became. The
// numbers and signs are the page's, not text of it: what is copied is the
// lines alone.

import { h } from "preact";
import { useMemo } from "preact/hooks";
import { cx } from "../dom.js";
import { memo } from "../hooks.js";
import { changedWords, familyOf, markedPieces, openBefore, piecesOf } from "./code.js";

/** @import { ComponentChildren } from "preact" */
/** @import { Left, Piece, Span } from "./code.js" */
/** @import { ReviewHunk, ReviewPart } from "../types" */

/**
 * A line of a diff to draw: what it is, its number on each side, none
 * where it is on the other one alone or not known, its pieces, and where
 * it is in the hunk
 * @typedef {object} DiffRow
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
  const texts = lines.map((line) => line.slice(1));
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

/** @param {{ at: number | null }} props */
const LineNumber = ({ at }) =>
  h("span", { class: "dline__n", "data-n": at === null ? "" : String(at), "aria-hidden": "true" });

/**
 * A line of a diff in one column
 * @param {{ row: DiffRow }} props
 */
function UnifiedLine({ row }) {
  return h(
    "div",
    { class: `dline dline--${row.kind}` },
    h(LineNumber, { at: row.old }),
    h(LineNumber, { at: row.now }),
    h("code", { class: "dline__code" }, h(CodePieces, { pieces: row.pieces }), "\n"),
  );
}

/**
 * A line of one side of a diff in two columns, nothing where the other
 * side alone has one
 * @param {{ row: DiffRow | null, side: "old" | "now" }} props
 */
function SideLine({ row, side }) {
  if (!row) return h("div", { class: "dline dline--none" });
  return h(
    "div",
    { class: `dline dline--${row.kind}` },
    h(LineNumber, { at: row[side] }),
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
 * A hunk: where it is in the file, what is said of it beside that, and
 * its lines
 * @param {{ hunk: ReviewHunk, path: string, split: boolean, children?: ComponentChildren }} props
 */
function Hunk({ hunk, path, split, children }) {
  const { rows, sides } = useMemo(() => drawnHunk(hunk, path), [hunk, path]);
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
    ),
    h(
      "div",
      { class: "dhunk__lines" },
      split
        ? sides.map(([was, is], at) =>
            h(
              "div",
              { key: at, class: "dpair" },
              h(SideLine, { row: was, side: "old" }),
              h(SideLine, { row: is, side: "now" }),
            ),
          )
        : rows.map((row, at) => h(UnifiedLine, { key: at, row })),
    ),
  );
}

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
 * The diff of a file, a part after another. noteOf: what is said over a
 * part, by its place. saidOf: what is said beside where a hunk is, given
 * the one before it in its part.
 * @param {{ parts: readonly ReviewPart[], path: string, split: boolean, noteOf: (at: number) => ComponentChildren, saidOf: (hunk: ReviewHunk, before: ReviewHunk | undefined) => ComponentChildren }} props
 */
function DiffDrawn({ parts, path, split, noteOf, saidOf }) {
  return h(
    "div",
    { class: cx("fdiff", split && "fdiff--split"), style: { "--digits": String(digitsOf(parts)) } },
    parts.map((part, at) => [
      noteOf(at),
      part.hunks.map((hunk, index) =>
        h(Hunk, { key: `${at}.${index}`, hunk, path, split }, saidOf(hunk, part.hunks[index - 1])),
      ),
    ]),
  );
}

// Drawn again only as what it is of changes, see memo
export const Diff = memo(DiffDrawn);
