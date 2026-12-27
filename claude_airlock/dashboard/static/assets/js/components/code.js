// The text of a file told apart for its colours, a line at a time: its
// comments, strings, numbers, keywords, and what is called. By the family
// of its language, which the name of the file says, and no closer: this
// is for the eye to find its way, never to say what the text means. What
// a line leaves open, a comment or a string, is given to the next one.
// And of a line in the place of another, the words that changed.

/**
 * What a piece of a line is, none of what has no colour of its own
 * @typedef {"comment" | "string" | "number" | "keyword" | "name"} PieceKind
 * @typedef {{ text: string, kind: PieceKind | null }} Piece
 */

/**
 * How the languages of a family are written. line and blocks: how its
 * comments start, to the end of the line and up to an end. quotes: those
 * of a string in a line, long: those a string goes over lines with.
 * key: what a line that starts with the name of a value ends it with.
 * marks: whether it is of tags. heads: whether a line starting with # is
 * a title.
 * @typedef {object} Family
 * @property {readonly string[]} [line]
 * @property {readonly (readonly [string, string])[]} [blocks]
 * @property {string} [quotes]
 * @property {readonly string[]} [long]
 * @property {ReadonlySet<string>} [keywords]
 * @property {boolean} [anyCase]
 * @property {RegExp} [key]
 * @property {boolean} [marks]
 * @property {boolean} [heads]
 */

/**
 * What a line leaves open for the next: what ends it, and what it is
 * @typedef {{ end: string, kind: "comment" | "string" } | null} Left
 */

// A line longer than this has no colours: one of a file no one wrote
const MOST_CHARS = 2000;

/** @param {string} words */
const wordsOf = (words) => new Set(words.split(" "));

const BRACES = wordsOf(
  "abstract any as async await bool boolean break case catch chan char class const continue " +
    "crate declare default defer delete do double else enum export extends extern false final " +
    "finally float fn for from func function get go goto if impl implements import in instanceof " +
    "int interface internal is keyof let long loop map match mod module mut namespace new nil " +
    "null number of override package private protected pub public range readonly record ref " +
    "return satisfies sealed select self set short signed sizeof static string struct super " +
    "switch template this throw throws trait true try type typedef typeof undefined union " +
    "unknown unsafe unsigned use using val var virtual void volatile when where while with yield",
);
const PYTHON = wordsOf(
  "False None True and as assert async await break case class continue def del elif else except " +
    "finally for from global if import in is lambda match nonlocal not or pass raise return self " +
    "try type while with yield",
);
const SHELL = wordsOf(
  "break case continue do done elif else esac eval exec exit export fi for function if in local " +
    "readonly return set shift source then trap unset until while",
);
const RUBY = wordsOf(
  "begin break class def do else elsif end ensure false for if in module next nil not or raise " +
    "require rescue return self super then true unless until when while yield",
);
const SQL = wordsOf(
  "add alter and as asc begin between by case check column commit constraint create cross default " +
    "delete desc distinct drop else end exists foreign from full group having if in index inner " +
    "insert into is join key left like limit not null offset on or order outer primary references " +
    "returning right rollback select set table then union unique update using values view when " +
    "where with",
);
const SCRIPTS = wordsOf(
  "and case data deriving do else elseif end false for function if import in instance let local " +
    "module nil not of or repeat return then true type until where while",
);
const LISP = wordsOf(
  "and cond defconst defcustom defmacro defn defun defvar if lambda let nil not or progn provide " +
    "quote require setq t unless when while",
);
const VALUES = wordsOf("false no null off on true yes");
const DOCKER = wordsOf(
  "add arg as cmd copy entrypoint env expose from healthcheck label run shell user volume workdir",
);

/** @type {readonly (readonly [string, string])[]} */
const STARRED = [["/*", "*/"]];
/** @type {readonly (readonly [string, string])[]} */
const MARKED = [["<!--", "-->"]];

/** @type {Record<string, Family>} */
const FAMILIES = {
  braces: { line: ["//"], blocks: STARRED, quotes: "\"'", long: ["`"], keywords: BRACES },
  // Its quotes alone say a lifetime as well as a character
  rust: { line: ["//"], blocks: STARRED, quotes: '"', keywords: BRACES },
  styles: { blocks: STARRED, quotes: "\"'", key: /^\s*[\w-]+(?=\s*:)/ },
  python: { line: ["#"], quotes: "\"'", long: ['"""', "'''"], keywords: PYTHON },
  shell: { line: ["#"], quotes: "\"'", keywords: SHELL },
  ruby: { line: ["#"], quotes: "\"'", keywords: RUBY },
  sql: { line: ["--"], blocks: STARRED, quotes: "'", keywords: SQL, anyCase: true },
  scripts: { line: ["--"], quotes: "\"'", keywords: SCRIPTS },
  lisp: { line: [";"], quotes: '"', keywords: LISP },
  values: { line: ["#"], quotes: "\"'", keywords: VALUES, key: /^\s*(?:- )?[\w./-]+(?=\s*[:=])/ },
  json: { quotes: '"', keywords: VALUES },
  docker: { line: ["#"], quotes: "\"'", keywords: DOCKER, anyCase: true },
  tags: { blocks: MARKED, quotes: '"', marks: true },
  prose: { blocks: MARKED, quotes: "`", heads: true },
};

// The family of a file by what its name ends with, or by its whole name
const ENDINGS = new Map(
  Object.entries({
    braces:
      "js mjs cjs jsx ts mts cts tsx java c h cc cpp cxx hpp hh cs go swift kt kts scala php " +
      "dart zig proto scad groovy gradle m mm",
    rust: "rs",
    styles: "css scss less",
    python: "py pyi pyw",
    shell: "sh bash zsh fish ksh bats",
    ruby: "rb rake gemspec",
    sql: "sql",
    scripts: "lua hs",
    lisp: "el lisp clj cljs scm",
    values: "yaml yml toml ini cfg conf tf hcl properties service",
    json: "json jsonc ipynb webmanifest",
    docker: "dockerfile",
    tags: "html htm xml svg vue svelte",
    prose: "md markdown mdx",
  }).flatMap(([family, endings]) =>
    endings.split(" ").map((ending) => /** @type {const} */ ([ending, family])),
  ),
);
const NAMES = new Map([
  ["makefile", "shell"],
  ["justfile", "shell"],
  ["dockerfile", "docker"],
  ["containerfile", "docker"],
  ["gemfile", "ruby"],
  ["rakefile", "ruby"],
]);

/**
 * The family of the language of a file by its name, none of one not known
 * @param {string} path
 * @returns {Family | null}
 */
export function familyOf(path) {
  const name = (path.split("/").at(-1) ?? "").toLowerCase();
  const ending = name.includes(".") ? (name.split(".").at(-1) ?? "") : "";
  const family = NAMES.get(name) ?? NAMES.get(name.split(".")[0] ?? "") ?? ENDINGS.get(ending);
  return (family && FAMILIES[family]) || null;
}

const WORD = /[A-Za-z_$][\w$]*/y;
const NUMBER = /(?:0[xob][\da-f_]+|\d[\d_]*(?:\.\d+)?(?:e[+-]?\d+)?)[a-z%]*/iy;
const TAG = /<\/?[A-Za-z][\w:.-]*/y;
const CALLED = /\s*\(/y;

/**
 * What a sticky pattern finds at a place of a text, empty for nothing
 * @param {RegExp} pattern
 * @param {string} text
 * @param {number} at
 */
function foundAt(pattern, text, at) {
  pattern.lastIndex = at;
  return pattern.exec(text)?.[0] ?? "";
}

/**
 * Where a string that starts before a place ends, past its quote, a
 * quote after a backslash passed over: -1 where the line does not end it
 * @param {string} text
 * @param {string} quote
 * @param {number} from
 */
function endOf(text, quote, from) {
  for (let at = from; at < text.length; at += 1) {
    if (text[at] === "\\") at += 1;
    else if (text.startsWith(quote, at)) return at + quote.length;
  }
  return -1;
}

/**
 * A line in pieces, each with what it is, and what it leaves open for
 * the next
 * @param {string} text
 * @param {Family | null} family
 * @param {Left} left What the line before left open
 * @returns {{ pieces: Piece[], left: Left }}
 */
export function piecesOf(text, family, left = null) {
  if (!family || text.length > MOST_CHARS) return { pieces: [{ text, kind: null }], left };
  /** @type {Piece[]} */
  const pieces = [];
  let plain = 0;
  let at = 0;
  /**
   * @param {number} end
   * @param {PieceKind} kind
   */
  const take = (end, kind) => {
    if (at > plain) pieces.push({ text: text.slice(plain, at), kind: null });
    if (end > at) pieces.push({ text: text.slice(at, end), kind });
    at = end;
    plain = end;
  };
  /**
   * Take what starts here up to its end, or the rest of the line, left
   * open for the next
   * @param {NonNullable<Left>} open
   * @param {number} from Where its end is looked for from
   * @returns {Left}
   */
  const takeOpen = (open, from) => {
    const found =
      open.kind === "string" ? endOf(text, open.end, from) : text.indexOf(open.end, from);
    const end = open.kind === "string" || found < 0 ? found : found + open.end.length;
    take(end < 0 ? text.length : end, open.kind);
    return end < 0 ? open : null;
  };

  let open = left ? takeOpen(left, 0) : null;
  if (open) return { pieces, left: open };
  if (at === 0 && family.heads && /^#{1,6} /.test(text)) take(text.length, "keyword");
  if (at === 0 && family.key) {
    const key = family.key.exec(text)?.[0] ?? "";
    at = key.length - key.trimStart().length;
    take(key.length, "name");
  }
  while (at < text.length) {
    const char = text[at] ?? "";
    const line = family.line?.find((one) => text.startsWith(one, at));
    // A # within a word is no comment: ${name#start} of a shell
    if (line && (line !== "#" || at === 0 || /\s/.test(text[at - 1] ?? ""))) {
      take(text.length, "comment");
      break;
    }
    const block = family.blocks?.find(([start]) => text.startsWith(start, at));
    if (block) {
      open = takeOpen({ end: block[1], kind: "comment" }, at + block[0].length);
      continue;
    }
    const long = family.long?.find((one) => text.startsWith(one, at));
    if (long) {
      open = takeOpen({ end: long, kind: "string" }, at + long.length);
      continue;
    }
    if (family.quotes?.includes(char)) {
      const end = endOf(text, char, at + 1);
      // One that does not end is no string: an apostrophe, a lifetime
      if (end < 0) at += 1;
      else take(end, "string");
      continue;
    }
    const tag = family.marks ? foundAt(TAG, text, at) : "";
    if (tag) {
      take(at + tag.length, "keyword");
      continue;
    }
    const word = foundAt(WORD, text, at);
    if (word) {
      const end = at + word.length;
      if (family.keywords?.has(family.anyCase ? word.toLowerCase() : word)) take(end, "keyword");
      else if (family.keywords && foundAt(CALLED, text, end)) take(end, "name");
      else at = end;
      continue;
    }
    const number = family.keywords ? foundAt(NUMBER, text, at) : "";
    if (number) take(at + number.length, "number");
    else at += 1;
  }
  at = text.length;
  take(at, "comment");
  return { pieces, left: open };
}

/**
 * What is open where some lines of a file start, told by the first of
 * them that ends what none before it started: the end of a comment, or of
 * a string over lines whose quotes come after its text or alone
 * @param {readonly string[]} lines
 * @param {Family | null} family
 * @returns {Left}
 */
export function openBefore(lines, family) {
  for (const line of lines) {
    for (const [start, end] of family?.blocks ?? []) {
      const ends = line.indexOf(end);
      const starts = line.indexOf(start);
      if (ends >= 0 && (starts < 0 || ends < starts)) return { end, kind: "comment" };
      if (starts >= 0) return null;
    }
    for (const quote of family?.long ?? []) {
      const parts = line.split(quote);
      if (parts.length === 1) continue;
      const before = parts[0]?.trimEnd() ?? "";
      const ends = parts.length === 2 && !parts[1]?.trim() && quote.length > 1;
      return ends && !/[=(,:[{]\s*\w{0,2}$/.test(before) ? { end: quote, kind: "string" } : null;
    }
  }
  return null;
}

/**
 * A part of a line, from a character up to another
 * @typedef {readonly [number, number]} Span
 */

const PARTS = /[\w$]+|\s+|[^\w\s$]/g;
// The parts of two lines compared one with each other, past which all
// between what they start and end with alike is told as changed
const MOST_PARTS = 160;
// The share of the longer of two lines both have, for one to be told as
// the other changed
const ALIKE = 0.5;

/**
 * What two lists of the parts of a line have in common, in order, as the
 * places of each pair
 * @param {readonly string[]} one
 * @param {readonly string[]} other
 * @returns {[number, number][]}
 */
function common(one, other) {
  const width = other.length + 1;
  const best = new Uint16Array((one.length + 1) * width);
  for (let at = one.length - 1; at >= 0; at -= 1) {
    for (let to = other.length - 1; to >= 0; to -= 1) {
      best[at * width + to] =
        one[at] === other[to]
          ? (best[(at + 1) * width + to + 1] ?? 0) + 1
          : Math.max(best[(at + 1) * width + to] ?? 0, best[at * width + to + 1] ?? 0);
    }
  }
  /** @type {[number, number][]} */
  const pairs = [];
  let at = 0;
  let to = 0;
  while (at < one.length && to < other.length) {
    if (one[at] === other[to]) pairs.push([at++, to++]);
    else if ((best[(at + 1) * width + to] ?? 0) >= (best[at * width + to + 1] ?? 0)) at += 1;
    else to += 1;
  }
  return pairs;
}

/**
 * The spans of the parts of a line not among those kept, those with
 * nothing but blanks between them as one, and never what the line is
 * indented by
 * @param {readonly string[]} parts
 * @param {ReadonlySet<number>} kept
 * @returns {Span[]}
 */
function spansOf(parts, kept) {
  /** @type {[number, number][]} */
  const spans = [];
  let from = 0;
  let blank = false;
  parts.forEach((part, at) => {
    const end = from + part.length;
    const last = spans.at(-1);
    if (!kept.has(at) && (at > 0 || part.trim())) {
      if (last && (last[1] === from || blank)) last[1] = end;
      else spans.push([from, end]);
      blank = false;
    } else blank = last !== undefined && last[1] === from && !part.trim();
    from = end;
  });
  return spans;
}

/**
 * What changed from a line to the one in its place: the spans of each
 * that the other has not, none where they have too little in common for
 * one to be the other changed
 * @param {string} old
 * @param {string} now
 * @returns {{ old: Span[], now: Span[] } | null}
 */
export function changedWords(old, now) {
  if (old.length > MOST_CHARS || now.length > MOST_CHARS) return null;
  const one = old.match(PARTS) ?? [];
  const other = now.match(PARTS) ?? [];
  let head = 0;
  while (head < one.length && head < other.length && one[head] === other[head]) head += 1;
  let tail = 0;
  while (
    tail < one.length - head &&
    tail < other.length - head &&
    one[one.length - 1 - tail] === other[other.length - 1 - tail]
  ) {
    tail += 1;
  }
  const oneMiddle = one.slice(head, one.length - tail);
  const otherMiddle = other.slice(head, other.length - tail);
  const pairs =
    oneMiddle.length > MOST_PARTS || otherMiddle.length > MOST_PARTS
      ? []
      : common(oneMiddle, otherMiddle);
  /** @type {Set<number>} */
  const kept = new Set();
  /** @type {Set<number>} */
  const keptNow = new Set();
  for (let at = 0; at < head; at += 1) {
    kept.add(at);
    keptNow.add(at);
  }
  for (const [at, to] of pairs) {
    kept.add(head + at);
    keptNow.add(head + to);
  }
  for (let at = 1; at <= tail; at += 1) {
    kept.add(one.length - at);
    keptNow.add(other.length - at);
  }
  let same = 0;
  for (const at of kept) same += one[at]?.trim().length ?? 0;
  const longest = Math.max(old.replace(/\s/g, "").length, now.replace(/\s/g, "").length);
  if (longest === 0 || same / longest < ALIKE) return null;
  return { old: spansOf(one, kept), now: spansOf(other, keptNow) };
}

/**
 * The pieces of a line cut where spans of it start and end, each with
 * whether it is within one
 * @param {readonly Piece[]} pieces
 * @param {readonly Span[]} spans
 * @returns {(Piece & { marked: boolean })[]}
 */
export function markedPieces(pieces, spans) {
  /** @type {(Piece & { marked: boolean })[]} */
  const cut = [];
  let from = 0;
  let next = 0;
  for (const piece of pieces) {
    const end = from + piece.text.length;
    let at = from;
    while (at < end) {
      while ((spans[next]?.[1] ?? Infinity) <= at) next += 1;
      const span = spans[next];
      const marked = span !== undefined && span[0] <= at;
      const to = Math.min(end, span === undefined ? end : marked ? span[1] : span[0]);
      cut.push({ text: piece.text.slice(at - from, to - from), kind: piece.kind, marked });
      at = to;
    }
    from = end;
  }
  return cut;
}
