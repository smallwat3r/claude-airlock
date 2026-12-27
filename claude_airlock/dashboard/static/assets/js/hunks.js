// The hunks of a diff as they are read, whoever draws them or keeps what
// was said of them: the numbers of their lines on each side, where they
// are in the file, and the lines of one a pick takes.

/** @import { ReviewHunk } from "./types" */

/** @typedef {Pick<ReviewHunk, "old" | "new" | "lines">} HunkLines */

/**
 * The lines of a hunk picked, by where they are in it. side: of two
 * columns, the one they were picked in, whose lines alone they are.
 * @typedef {{ side: "old" | "now" | null, from: number, to: number }} Picked
 */

/**
 * The key a hunk is known by among those of a diff
 * @param {number} part
 * @param {number} hunk
 */
export const hunkKey = (part, hunk) => `${part}.${hunk}`;

/**
 * The lines of a hunk a pick takes, by where they are in it
 * @param {readonly string[]} lines
 * @param {Picked} pick
 */
export function pickedLines(lines, { side, from, to }) {
  const other = side === "old" ? "+" : side === "now" ? "-" : null;
  const [low, high] = from < to ? [from, to] : [to, from];
  return lines.flatMap((line, at) => (at < low || at > high || line[0] === other ? [] : [at]));
}

/**
 * The number of each line of a hunk on each side, none on one that has
 * not the line, or where it is not known
 * @param {HunkLines} hunk
 * @returns {{ old: number | null, now: number | null }[]}
 */
export function numbersOf(hunk) {
  let { old, new: now } = hunk;
  return hunk.lines.map((line) => {
    const said = { old: line[0] === "+" ? null : old, now: line[0] === "-" ? null : now };
    if (said.old !== null) old = said.old + 1;
    if (said.now !== null) now = said.now + 1;
    return said;
  });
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
 * @param {HunkLines} hunk
 */
export function hunkSaid(hunk) {
  if (hunk.old === null || hunk.new === null) return "@@ line not known @@";
  const { old, now } = lengthsOf(hunk.lines);
  // A side that holds no line is at the one before it
  return `@@ -${old ? hunk.old : hunk.old - 1},${old} +${now ? hunk.new : hunk.new - 1},${now} @@`;
}
