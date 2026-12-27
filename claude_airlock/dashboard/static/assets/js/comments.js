// What the reader writes on lines of the code the dashboard shows, to be
// sent to a session as a prompt once they are done (see
// components/comments.js). Kept in the browser alone, by what they are of
// (see Scope), until they are removed. Each holds the lines it is on as
// they were read: these say where it goes in what is shown later, and are
// quoted in the prompt.

import { signal } from "@preact/signals";
import { keep, kept } from "./dom.js";
import { unseenShown } from "./format.js";

/** @import { ReviewHunk, ReviewPart } from "./types" */

/**
 * A comment. scope: what it was written on, see scopeOf. from and to: the
 * first and last of its lines, by their numbers in the file as it became,
 * or as it was before where it is on lines removed alone (old), null
 * where these are not known. lines: each as a diff has it. sent: whether
 * it was given to a session since it was written.
 * @typedef {object} Comment
 * @property {string} id
 * @property {string} scope
 * @property {string} path
 * @property {boolean} old
 * @property {number | null} from
 * @property {number | null} to
 * @property {string[]} lines
 * @property {string} text
 * @property {boolean} sent
 */

/**
 * The lines of a hunk picked, by where they are in it. side: of two
 * columns, the one they were picked in, whose lines alone they are.
 * @typedef {{ side: "old" | "now" | null, from: number, to: number }} Picked
 */

const KEY = "airlock-comments";
// The most kept, the latest, and the longest one
const MOST_KEPT = 200;
export const MOST_COMMENT = 8000;
// The lines of code a comment keeps and a prompt quotes, the first and
// the last of more
const MOST_QUOTED = 12;

/**
 * What comments are of: the changes of a conversation, or the code of a
 * project as it is
 * @param {string} slug
 * @param {string} [conversation]
 */
export const scopeOf = (slug, conversation = "") => `${slug} ${conversation}`;

/** @returns {Comment[]} */
function read() {
  try {
    /** @type {unknown} */
    const said = JSON.parse(kept(KEY) ?? "[]");
    return Array.isArray(said)
      ? said.filter((one) => typeof one?.id === "string" && Array.isArray(one.lines))
      : [];
  } catch {
    return [];
  }
}

// Every comment, the first written first
export const comments = signal(read());

// Written on another tab of the browser, for neither to undo the other
if (typeof window !== "undefined") {
  window.addEventListener?.("storage", (event) => {
    if (event.key === KEY) comments.value = read();
  });
}

/** @param {Comment[]} all */
function put(all) {
  comments.value = all.slice(-MOST_KEPT);
  keep(KEY, all.length ? JSON.stringify(comments.value) : null);
}

let made = 0;
/** An id no other comment has, of this tab or another */
const newId = () => {
  made += 1;
  return `${Date.now()}.${Math.random().toString(36).slice(2)}.${made}`;
};

/** @param {Omit<Comment, "id" | "sent">} written */
export const addComment = (written) =>
  put([...comments.value, { ...written, id: newId(), sent: false }]);

/**
 * Write a comment again, which is to be sent then
 * @param {string} id
 * @param {string} text
 */
export const rewriteComment = (id, text) =>
  put(comments.value.map((one) => (one.id === id ? { ...one, text, sent: false } : one)));

/** @param {readonly string[]} ids */
export const removeComments = (ids) => put(comments.value.filter((one) => !ids.includes(one.id)));

/** @param {readonly string[]} ids */
export const markSent = (ids) =>
  put(comments.value.map((one) => (ids.includes(one.id) ? { ...one, sent: true } : one)));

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
 * The numbers of the lines of a hunk, on each side
 * @param {Pick<ReviewHunk, "old" | "new" | "lines">} hunk
 */
function numbersOf(hunk) {
  let { old, new: now } = hunk;
  return hunk.lines.map((line) => {
    const said = { old, now };
    if (old !== null && line[0] !== "+") old += 1;
    if (now !== null && line[0] !== "-") now += 1;
    return said;
  });
}

/**
 * What a comment on some lines of a hunk holds of them
 * @param {Pick<ReviewHunk, "old" | "new" | "lines">} hunk
 * @param {Picked} pick
 * @returns {{ old: boolean, from: number | null, to: number | null, lines: string[] }}
 */
export function commentedOn(hunk, pick) {
  const picked = pickedLines(hunk.lines, pick);
  const old = pick.side === "old" || picked.every((at) => hunk.lines[at]?.[0] === "-");
  // Its numbers on one side are of the lines that side has
  const on = picked.filter((at) => old || hunk.lines[at]?.[0] !== "-");
  const numbers = numbersOf(hunk);
  /** @param {number | undefined} at */
  const numberAt = (at) => (at === undefined ? null : (numbers[at]?.[old ? "old" : "now"] ?? null));
  const lines = picked.map((at) => hunk.lines[at] ?? "");
  const half = MOST_QUOTED / 2;
  return {
    old,
    from: numberAt(on[0]),
    to: numberAt(on.at(-1)),
    lines:
      lines.length > MOST_QUOTED ? [...lines.slice(0, half), "", ...lines.slice(-half)] : lines,
  };
}

/**
 * Where a comment goes in the parts of a diff: under the last line it is
 * on, by its text and number, or by its text where one line alone has it,
 * null where none does any more
 * @param {readonly ReviewPart[]} parts
 * @param {Pick<Comment, "lines" | "old" | "to">} comment
 * @returns {{ part: number, hunk: number, at: number } | null}
 */
export function placeOf(parts, { lines, old, to }) {
  const last = lines.at(-1) ?? "";
  /** @type {{ part: number, hunk: number, at: number, number: number | null }[]} */
  const alike = [];
  parts.forEach((one, part) =>
    one.hunks.forEach((held, hunk) => {
      const numbers = numbersOf(held);
      held.lines.forEach((line, at) => {
        // A line added is the same one once it is there already
        const same = line.slice(1) === last.slice(1) && (line[0] === "-") === (last[0] === "-");
        if (same)
          alike.push({ part, hunk, at, number: numbers[at]?.[old ? "old" : "now"] ?? null });
      });
    }),
  );
  const found =
    alike.find((one) => one.number !== null && one.number === to) ??
    (alike.length === 1 ? alike[0] : undefined);
  return found ? { part: found.part, hunk: found.hunk, at: found.at } : null;
}

/**
 * The lines a comment is on, by their numbers
 * @param {Pick<Comment, "from" | "to" | "old">} comment
 */
export function linesNamed({ from, to, old }) {
  if (from === null || to === null) return "";
  return `${from === to ? `line ${from}` : `lines ${from} to ${to}`}${old ? ", before" : ""}`;
}

/**
 * Comments as a prompt: under what they are on, each after its file, the
 * numbers of its lines and the lines themselves, quoted with what shows
 * nothing said (see unseenShown): the session wrote them, and nothing of
 * them is to be a key of the terminal they are pasted in
 * @param {string} heading
 * @param {readonly Comment[]} some
 * @param {(path: string) => string} pathOf
 */
export function promptOf(heading, some, pathOf) {
  const said = some.map((one) => {
    const named = linesNamed(one);
    const quoted = one.lines.map((line) => `> ${line ? unseenShown(line) : "..."}`);
    const where = unseenShown(pathOf(one.path));
    return [`${where}${named ? `, ${named}` : ""}`, ...quoted, one.text.trim()].join("\n");
  });
  return [heading, ...said].join("\n\n");
}
