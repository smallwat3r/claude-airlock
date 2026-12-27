// A file as it is, to be read: its lines by their numbers (see lines.js),
// commented on as those of a diff are (see diff.js), of which it is one
// that changes nothing. A long file is drawn some lines at a time, as the
// reader comes near the end of those drawn.

import { h } from "preact";
import { useMemo, useRef, useState } from "preact/hooks";
import { unseenShown } from "../format.js";
import { memo, useNearEnd } from "../hooks.js";
import { hunkKey, pickedLines } from "../hunks.js";
import { familyOf, piecesOf } from "./code.js";
import { CodeLine, usePicking } from "./lines.js";

/** @import { ComponentChildren } from "preact" */
/** @import { Left, Piece } from "./code.js" */
/** @import { DiffPicked, OnPick } from "./diff.js" */
/** @import { ReviewPart } from "../types" */

// The lines of a file drawn as one, and how many of those more at a time
export const BLOCK = 250;
const BLOCKS_MORE = 4;
// The one hunk a file as it is makes, see unchanged
const WHOLE = Object.freeze({ part: 0, hunk: 0 });

/**
 * The lines of a text, the end of its last one no line of its own
 * @param {string} text
 */
export function linesOf(text) {
  const lines = text.split(/\r?\n/);
  if (lines.at(-1) === "") lines.pop();
  return lines;
}

/**
 * A text as a diff of one part that changes nothing, which is what is
 * commented on
 * @param {string} text
 * @returns {ReviewPart[]}
 */
export function unchanged(text) {
  const lines = linesOf(text).map((line) => ` ${line}`);
  return [{ rewritten: false, hunks: [{ old: 1, new: 1, lines, by: [] }] }];
}

/**
 * What gives the blocks of a file in the colours of its language, each
 * worked out once, as it is first asked for: a line can be in a comment or
 * a string that one before it opened
 * @param {readonly string[]} lines
 * @param {string} path
 */
export function blocksOf(lines, path) {
  const family = familyOf(path);
  /** @type {Piece[][][]} */
  const read = [];
  /** @type {Left} */
  let left = null;
  return {
    many: Math.ceil(lines.length / BLOCK),
    /** @param {number} at */
    of(at) {
      while (read.length <= at) {
        const from = read.length * BLOCK;
        read.push(
          lines.slice(from, from + BLOCK).map((line) => {
            const found = piecesOf(unseenShown(line), family, left);
            left = found.left;
            return found.pieces;
          }),
        );
      }
      return read[at] ?? [];
    },
  };
}

/**
 * Some lines of a file. from: how many come before them. low and high: the
 * lines picked of the file, by their places. under: what is shown under
 * each.
 * @param {{ block: readonly (readonly Piece[])[], from: number, low: number | null, high: number | null, under: ReadonlyMap<number, ComponentChildren> | null }} props
 */
function BlockDrawn({ block, from, low, high, under }) {
  return h(
    "div",
    { class: "source__block", style: { "--lines": String(block.length) } },
    block.map((pieces, index) => {
      const place = from + index;
      const picked = low !== null && high !== null && place >= low && place <= high;
      const said = under?.get(place);
      return [
        h(CodeLine, { key: place, at: place, numbers: [place + 1], pieces, picked }),
        said ? h("div", { key: `under-${place}`, class: "dunder" }, said) : null,
      ];
    }),
  );
}

// Drawn again only as what is shown of its own lines changes
const Block = memo(BlockDrawn);

/**
 * What is under the lines of a block, null for nothing, for the block not
 * to be drawn again as what is under others changes
 * @param {ReadonlyMap<number, ComponentChildren> | undefined} under
 * @param {number} from
 */
function underBlock(under, from) {
  const within = [...(under ?? [])].filter(([at]) => at >= from && at < from + BLOCK);
  return within.length ? new Map(within) : null;
}

/**
 * A file. chosen, more, onPick and under as Diff has them.
 * @param {{ parts: readonly ReviewPart[], path: string, chosen: DiffPicked | null, more: boolean, onPick: OnPick, under: ReadonlyMap<string, ReadonlyMap<number, ComponentChildren>> }} props
 */
export function Source({ parts, path, chosen, more, onPick, under }) {
  const lines = parts[WHOLE.part]?.hunks[WHOLE.hunk]?.lines ?? [];
  const blocks = useMemo(
    () =>
      blocksOf(
        lines.map((line) => line.slice(1)),
        path,
      ),
    [lines, path],
  );
  const [drawn, setDrawn] = useState(BLOCKS_MORE);
  const end = useRef(/** @type {HTMLDivElement | null} */ (null));
  useNearEnd(end, () => {
    if (drawn < blocks.many) setDrawn(drawn + BLOCKS_MORE);
  });
  const picking = usePicking(chosen?.picked ?? null, more, (picked, done) =>
    onPick({ ...WHOLE, picked }, done),
  );
  const picked = chosen ? pickedLines(lines, chosen.picked) : [];
  const [low, high] = [picked[0] ?? null, picked.at(-1) ?? null];
  const said = under.get(hunkKey(WHOLE.part, WHOLE.hunk));
  return h(
    "div",
    {
      class: "fdiff source",
      style: { "--digits": String(Math.max(3, String(lines.length).length)) },
      ...picking,
    },
    Array.from({ length: Math.min(drawn, blocks.many) }, (_, index) => {
      const from = index * BLOCK;
      const isIn = low !== null && high !== null && low < from + BLOCK && high >= from;
      return h(Block, {
        key: index,
        block: blocks.of(index),
        from,
        low: isIn ? low : null,
        high: isIn ? high : null,
        under: underBlock(said, from),
      });
    }),
    h("div", { ref: end, class: "source__end" }),
  );
}
