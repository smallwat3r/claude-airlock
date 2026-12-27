// A diff as it is reviewed: the hunks of a file, each line with its
// number on both sides (see lines.js), and of a line in the place of
// another the words that changed. Drawn in one column, or in two, the file
// as it was beside what it became.

import { h } from "preact";
import { useMemo } from "preact/hooks";
import { cx } from "../dom.js";
import { unseenShown } from "../format.js";
import { memo } from "../hooks.js";
import { hunkKey, hunkSaid, numbersOf, pickedLines } from "../hunks.js";
import { changedWords, familyOf, markedPieces, openBefore, piecesOf } from "./code.js";
import { CodeLine, usePicking } from "./lines.js";

/** @import { ComponentChildren } from "preact" */
/** @import { HunkLines, Picked } from "../hunks.js" */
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
 * @param {HunkLines} hunk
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
  const numbers = numbersOf(hunk);
  const rows = lines.map((line, at) => {
    const kind = KINDS[line[0] ?? " "] ?? "same";
    const read = piecesOf(texts[at] ?? "", family, kind === "removed" ? open.old : open.now);
    if (kind !== "added") open.old = read.left;
    if (kind !== "removed") open.now = read.left;
    const { old, now } = numbers[at] ?? { old: null, now: null };
    return { at, kind, old, now, pieces: markedPieces(read.pieces, words.get(at) ?? []) };
  });
  /** @param {number | null} at */
  const rowAt = (at) => (at === null ? null : (rows[at] ?? null));
  return { rows, sides: beside.map(([was, is]) => [rowAt(was), rowAt(is)]) };
}

/**
 * A line of a diff, of one side of it in two columns, nothing where the
 * other side alone has one. picked: whether it is among those picked.
 * @param {{ row: DiffRow | null, side?: "old" | "now", picked?: boolean }} props
 */
function LineDrawn({ row, side, picked = false }) {
  if (!row) return h("div", { class: "dline dline--none" });
  const { at, kind, pieces } = row;
  const numbers = side ? [row[side]] : [row.old, row.now];
  return h(CodeLine, { at, kind, side, numbers, pieces, picked });
}

// Drawn again only as it is picked, not for each of the others
const Line = memo(LineDrawn);

/**
 * A hunk: where it is in the file, what is said of it beside that, and
 * its lines. part and place: which one it is of the diff, before: the one
 * before it in its part. picked: those of its lines picked, more: whether
 * others can be added to them, see usePicking. under: what is shown under
 * a line, by where it is in the hunk. onPick and saidOf as Diff has them.
 * @param {{ hunk: ReviewHunk, before: ReviewHunk | undefined, part: number, place: number, path: string, split: boolean, picked: Picked | null, more: boolean, onPick: OnPick, under: ReadonlyMap<number, ComponentChildren> | undefined, saidOf: SaidOf }} props
 */
function HunkDrawn({
  hunk,
  before,
  part,
  place,
  path,
  split,
  picked,
  more,
  onPick,
  under,
  saidOf,
}) {
  const { rows, sides } = useMemo(() => drawnHunk(hunk, path), [hunk, path]);
  const taken = useMemo(
    () => new Set(picked ? pickedLines(hunk.lines, picked) : []),
    [hunk, picked],
  );
  /** @param {Picked} lines @param {boolean} done */
  const pick = (lines, done) => onPick({ part, hunk: place, picked: lines }, done);
  const picking = usePicking(picked, more, pick);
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
    pick({ side: null, from: changed[0] ?? 0, to: changed.at(-1) ?? 0 }, true);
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
      saidOf(hunk, before),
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

// Drawn again only as its own lines are picked or said something under
const Hunk = memo(HunkDrawn);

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
 * The lines picked of a diff: the part of it and the hunk they are in, by
 * their places
 * @typedef {{ part: number, hunk: number, picked: Picked }} DiffPicked
 */

/** @typedef {(chosen: DiffPicked, done: boolean) => void} OnPick */
/** @typedef {(hunk: ReviewHunk, before: ReviewHunk | undefined) => ComponentChildren} SaidOf */

/**
 * The diff of a file, a part after another. noteOf: what is said over a
 * part, by its place. saidOf: what is said beside where a hunk is, given
 * the one before it in its part. chosen: the lines picked, more: whether
 * a tap adds to them, onPick told of others. under: what is shown under
 * the lines of each hunk, by its key.
 * @param {{ parts: readonly ReviewPart[], path: string, split: boolean, noteOf: (at: number) => ComponentChildren, saidOf: SaidOf, chosen: DiffPicked | null, more: boolean, onPick: OnPick, under: ReadonlyMap<string, ReadonlyMap<number, ComponentChildren>> }} props
 */
function DiffDrawn({ parts, path, split, noteOf, saidOf, chosen, more, onPick, under }) {
  return h(
    "div",
    { class: cx("fdiff", split && "fdiff--split"), style: { "--digits": String(digitsOf(parts)) } },
    parts.map(({ hunks }, part) => [
      noteOf(part),
      hunks.map((hunk, place) => {
        const picked = chosen?.part === part && chosen.hunk === place ? chosen.picked : null;
        return h(Hunk, {
          key: hunkKey(part, place),
          hunk,
          before: hunks[place - 1],
          part,
          place,
          path,
          split,
          picked,
          more: picked !== null && more,
          onPick,
          under: under.get(hunkKey(part, place)),
          saidOf,
        });
      }),
    ]),
  );
}

// Drawn again only as what it is of changes, see memo
export const Diff = memo(DiffDrawn);
