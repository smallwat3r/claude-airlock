// What a run or a conversation left on the host, as the server lists it
// (see records.py): each record with what it is, its path, its size, when
// it was last written and whether it is there, and why not. A path is
// data, selectable, with a button that copies it. One the server had to
// change to show it, a name a session chose with what a page does not
// show or past the length shown, is not copied: it is not where the file
// is.

import { h } from "preact";
import { useState } from "preact/hooks";
import { cx } from "../dom.js";
import * as fmt from "../format.js";
import { link } from "../router.js";
import { dataTable } from "./table.js";
import { CopyButton, Facts, Tag } from "./ui.js";

/** @import { Column } from "./table.js" */
/** @import { Tone } from "./ui.js" */
/** @import { Found, KeptRecord, RecordShelf } from "../types" */

/**
 * A record with its place among those of its shelf, the order the server
 * gives them in
 * @typedef {KeptRecord & { at: number }} Placed
 */

// What is at a record's path, as a page says it, and in what tone: what is
// there plainly, a link or another kind of file where a file is to be as
// what calls for a look, what the dashboard cannot look at as a warning
/** @type {Record<Found, { word: string, tone: Tone | null }>} */
const FOUND = {
  file: { word: "file", tone: null },
  directory: { word: "dir", tone: null },
  link: { word: "link", tone: "serious" },
  other: { word: "other", tone: "serious" },
  missing: { word: "missing", tone: null },
  unseen: { word: "unseen", tone: "warning" },
};
// Of a record that is not there, its path is where it would be
const ABSENT = new Set(["missing", "unseen"]);
// How many records a shelf shows until the reader asks for them all
export const FIRST_SHOWN = 3;

/**
 * Whether a record is not there to be looked at
 * @param {KeptRecord} one
 */
export const absent = (one) => ABSENT.has(one.found);

/**
 * What is at a record's path, a word, in a tag where it calls for a look
 * @param {{ one: KeptRecord }} props
 */
function FoundWord({ one }) {
  const { word, tone } = FOUND[one.found] ?? FOUND.other;
  if (tone) return h(Tag, { tone }, word);
  return h("span", { class: absent(one) ? "text-quiet" : undefined }, word);
}

/**
 * Where a record is, as one line: in its volume of docker, or on the host
 * @param {KeptRecord} one
 */
export const placeOf = (one) => (one.volume ? `${one.volume}:${one.path}` : one.path);

/**
 * What copying a record's path copies: the path, none of one the server
 * had to change to show it, which is not where the file is
 * @param {KeptRecord} one
 */
export const copyOf = (one) => (one.altered ? null : one.path);

// What is said of a path the server had to change to show it
const ALTERED = "its name holds what is not shown, or is longer than is shown: not copied";

/**
 * What the note of a record says: why it is not there, what more there
 * is to say of it, or that its path is not where it is
 * @param {KeptRecord} one
 */
export const noteOf = (one) => one.note || (one.altered ? ALTERED : "");

/**
 * The button that copies a record's path, none where it is not copied
 * @param {{ one: KeptRecord }} props
 */
function CopyPath({ one }) {
  const text = copyOf(one);
  return text === null ? null : h(CopyButton, { text, label: "Copy the path" });
}

/**
 * Where a record is, as its directory and its name: the name is what
 * tells the records of a shelf apart, and is cut short last
 * @param {KeptRecord} one
 * @returns {[string, string]}
 */
export function splitPlace(one) {
  const place = placeOf(one);
  const at = Math.max(place.lastIndexOf("/"), one.volume ? one.volume.length : -1);
  return [place.slice(0, at + 1), place.slice(at + 1)];
}

/**
 * A record's path in a cell, its directory cut short with an ellipsis
 * before its name is, whole in its title, and a button that copies it
 * where it is the path itself
 * @param {{ one: KeptRecord }} props
 */
function PathCell({ one }) {
  const [directory, name] = splitPlace(one);
  return h(
    "span",
    { class: cx("cell-line", absent(one) && "text-quiet") },
    h(
      "span",
      { class: "record__place", title: placeOf(one) },
      h("span", { class: "record__dir" }, directory),
      h("span", { class: "record__name" }, name),
    ),
    h(CopyPath, { one }),
  );
}

/**
 * All a record holds, as its row opens: its path whole, and what more is
 * said of it
 * @param {{ one: KeptRecord }} props
 */
function RecordDetail({ one }) {
  return h(Facts, {
    rows: [
      [
        "path",
        h(
          "span",
          { class: "record__path" },
          h("code", { class: "record__whole" }, one.path),
          h(CopyPath, { one }),
        ),
      ],
      one.volume ? ["volume", `${one.volume}, a volume of docker's`] : null,
      ["is", h(FoundWord, { one })],
      one.note ? ["note", one.note] : null,
      one.altered ? ["shown", ALTERED] : null,
      fmt.isNumber(one.size)
        ? ["size", `${fmt.bytes(one.size)}, ${fmt.count(one.size)} bytes`]
        : null,
      fmt.isNumber(one.written) ? ["written", fmt.fullTime(one.written)] : null,
      fmt.isNumber(one.lines) ? ["lines of it", fmt.count(one.lines)] : null,
    ],
  });
}

/** @type {Column<Placed>[]} */
// In the order the server gives them, by kind: none sorts, the columns of
// every shelf as wide as those of the others
const COLUMNS = [
  {
    id: "what",
    label: "what",
    sortable: false,
    sort: (one) => one.at,
    className: "col-what",
    cell: (one) => one.what,
  },
  {
    id: "path",
    label: "path",
    sortable: false,
    data: true,
    className: "col-path",
    cell: (one) => h(PathCell, { one }),
  },
  {
    id: "size",
    label: "size",
    numeric: true,
    sortable: false,
    className: "col-size",
    cell: (one) => (fmt.isNumber(one.size) ? fmt.bytes(one.size) : fmt.NONE),
  },
  {
    id: "written",
    label: "written",
    data: true,
    sortable: false,
    className: "col-written",
    cell: (one) => fmt.when(one.written),
  },
  {
    id: "found",
    label: "is",
    sortable: false,
    className: "col-found",
    cell: (one) => h(FoundWord, { one }),
  },
  {
    id: "note",
    label: "note",
    sortable: false,
    className: "col-note",
    cell: (one) => {
      const note = noteOf(one);
      return note ? h("span", { class: "cell-name text-quiet", title: note }, note) : null;
    },
  },
];

// The column of the lines of a record of the launcher's that are of a
// run, after the time
/** @type {Column<Placed>} */
const LINES = {
  id: "lines",
  label: "lines",
  numeric: true,
  sortable: false,
  className: "col-lines",
  cell: (one) => (fmt.isNumber(one.lines) ? fmt.count(one.lines) : fmt.NONE),
};

/**
 * What a shelf leaves out, as said under it, none of one listed whole:
 * at least so many where the server stopped counting
 * @param {RecordShelf} shelf
 */
export function unlistedSaid(shelf) {
  if (!shelf.more) return null;
  const least = shelf.counted ? "" : "at least ";
  return `${least}${fmt.count(shelf.more)} more ${shelf.more_of}, not listed`;
}

/**
 * What a shelf leaves out, under it
 * @param {{ shelf: RecordShelf }} props
 */
function Unlisted({ shelf }) {
  const text = unlistedSaid(shelf);
  return text === null ? null : h("p", { class: "unlisted" }, text);
}

/**
 * The title of a shelf: of a conversation, a link to its record tab
 * @param {{ shelf: RecordShelf, slug: string }} props
 */
function ShelfTitle({ shelf, slug }) {
  const count = shelf.records.length
    ? h("span", { class: "box__count" }, fmt.count(shelf.records.length + shelf.more))
    : null;
  if (!shelf.conversation) return h("h3", { class: "box__title" }, shelf.title, count);
  return h(
    "h3",
    { class: "box__title" },
    "conversation ",
    h(
      "a",
      { class: "link", href: link.conversation(slug, shelf.conversation, undefined, "record") },
      fmt.shortId(shelf.conversation),
    ),
    count,
  );
}

/**
 * The button under a shelf that shows the records it keeps back, or keeps
 * them back again
 * @param {{ hidden: number, whole: boolean, onToggle: () => void, caption: string }} props
 */
function ShelfMore({ hidden, whole, onToggle, caption }) {
  return h(
    "button",
    {
      class: "btn btn--sm records__more",
      type: "button",
      "aria-expanded": whole ? "true" : "false",
      "aria-label": whole
        ? `${caption}: show the first ${FIRST_SHOWN} only`
        : `${caption}: show ${fmt.plural(hidden, "more record")}`,
      onClick: onToggle,
    },
    whole ? "fewer" : `+${fmt.count(hidden)} more`,
  );
}

/**
 * One shelf of records, a table of them: its first few, then all of them
 * once the reader asks, in the order they chose
 * @param {{ shelf: RecordShelf, slug: string }} props
 */
function Shelf({ shelf, slug }) {
  const [whole, setWhole] = useState(false);
  const rows = shelf.records.map((one, at) => ({ ...one, at }));
  const lined = rows.some((one) => fmt.isNumber(one.lines));
  const hidden = Math.max(0, rows.length - FIRST_SHOWN);
  const caption = shelf.title || `Conversation ${shelf.conversation}`;
  return h(
    "section",
    { class: "records__shelf" },
    shelf.title || shelf.conversation ? h(ShelfTitle, { shelf, slug }) : null,
    rows.length
      ? dataTable({
          caption,
          rows,
          rowKey: (one) => `${one.at} ${one.path}`,
          sortBy: "what",
          descending: false,
          columns: lined ? [...COLUMNS.slice(0, 4), LINES, ...COLUMNS.slice(4)] : COLUMNS,
          detail: (one) => h(RecordDetail, { one }),
          compact: true,
          most: whole ? undefined : FIRST_SHOWN,
        })
      : null,
    hidden
      ? h(ShelfMore, { hidden, whole, caption, onToggle: () => setWhole((was) => !was) })
      : null,
    h(Unlisted, { shelf }),
  );
}

/**
 * The records of a run or of a conversation, a table of each shelf.
 * slug: the project's, which a conversation's shelf leads to.
 * @param {{ shelves: readonly RecordShelf[], slug: string }} props
 */
export function RecordShelves({ shelves, slug }) {
  return h(
    "div",
    { class: "records" },
    shelves.map((shelf, at) => h(Shelf, { key: `${at} ${shelf.title}`, shelf, slug })),
  );
}
