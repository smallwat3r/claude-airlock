// A table read from the API a page at a time. What it shows is filtered
// and put in order on the server (see queries.py), so a filter or a sort
// is of all there is, not of the rows shown. Under its last row, what is
// still being read, and the pages to turn to, the one shown kept in the
// page's link for a reload or Back to come back to it (see keepPage).

import { h } from "preact";
import { useEffect, useLayoutEffect, useRef, useState } from "preact/hooks";
import { Latest, Locked } from "../api.js";
import { cx, scrollerOf } from "../dom.js";
import * as fmt from "../format.js";
import { currentPage, goLocked, keepPage } from "../router.js";
import { dataTable } from "./table.js";
import { ErrorState, Loading, Scanner } from "./ui.js";

/** @import { ComponentChildren, FunctionComponent } from "preact" */
/** @import { Query } from "../api.js" */
/** @import { TableProps } from "./table.js" */

// How many rows a page holds unless told
const PAGE = 50;
// How often a list is read again while the server still reads what its
// rows are made of
const PENDING_EVERY = 2500;
// The pages named either side of the one shown, see pageSpan
const AROUND = 1;

/**
 * How many rows a list has, and of how many there are when a query left
 * some out: "873 sessions, of 1,204". Without a name for them, the counts
 * alone.
 * @param {number} total
 * @param {number} all
 * @param {string} [one]
 * @param {string} [many]
 */
export function listCount(total, all, one = "", many = one ? `${one}s` : "") {
  const counted = `${fmt.count(total)}${one ? ` ${total === 1 ? one : many}` : ""}`;
  return total === all ? counted : `${counted}, of ${fmt.count(all)}`;
}

/**
 * How many pages so many rows make, one at least
 * @param {number} total
 * @param {number} size
 */
export const pagesOf = (total, size) => Math.max(1, Math.ceil(total / size));

/**
 * The pages from one to another
 * @param {number} from
 * @param {number} to
 */
const run = (from, to) => Array.from({ length: to - from + 1 }, (_, at) => from + at);

/**
 * The pages to name of so many, at the one shown: the first, the last and
 * those around the one shown, null where those between are left out. As
 * many whichever is shown, of more than fit, for the buttons not to move
 * as the pages are turned: 1 2 3 4 5 … 18, 1 … 7 8 9 … 18.
 * @param {number} at
 * @param {number} last
 * @returns {(number | null)[]}
 */
export function pageSpan(at, last) {
  const slots = 2 * AROUND + 5;
  if (last <= slots) return run(1, last);
  const shown = Math.min(Math.max(at, 1), last);
  if (shown <= AROUND + 3) return [...run(1, slots - 2), null, last];
  if (shown >= last - AROUND - 2) return [1, null, ...run(last - slots + 3, last)];
  return [1, null, ...run(shown - AROUND, shown + AROUND), null, last];
}

/** @typedef {{ total: number, all: number }} Counts */

/**
 * Of a list the server fills in as it reads in the background: how many
 * of what an answer is made of are not read yet, how many times a query
 * is read again for them, and what the list says meanwhile
 * @template {Counts} A
 * @typedef {{ count: (answer: A) => number, tries: number, label: string }} Pending
 */

/**
 * What the table shows: its rows, the page they are of and how many rows
 * there are in all, the page turned to and not read yet (0 for none), how
 * many times a page was turned to, whether the server is still reading
 * what the rows are made of, and what went wrong with the latest request,
 * with a way to try it again
 * @template R
 * @typedef {{ answered: boolean, rows: readonly R[], at: number, total: number, toward: number, turned: number, reading: boolean, problem: { error: unknown, retry: () => void } | null }} Snapshot
 */

/**
 * What a list asks of the API and does with each answer, given anew as
 * the page is drawn
 * @template {Counts} A, R
 * @typedef {object} Inputs
 * @property {(asked: Query, signal: AbortSignal) => Promise<A>} read
 * @property {Query} ask
 * @property {(answer: A) => readonly R[]} rowsOf
 * @property {(row: R) => string} rowKey
 * @property {number} page
 * @property {Pending<A> | null} pending
 * @property {((answer: A, reading: boolean) => void) | undefined} onAnswer
 */

// The requests of a list, one at a time, and the page they came to: told
// to the table as a snapshot after each
/**
 * @template {Counts} A, R
 */
class Pages {
  /** @type {readonly R[]} */
  rows = [];
  // Whether an answer came, to show the table from then on
  answered = false;
  at = 1;
  total = 0;
  toward = 0;
  turned = 0;
  reading = false;
  sort = { key: "", descending: true };
  // How many times the query was read again for what is still read
  tries = 0;
  timer = 0;
  requests = new Latest();

  /**
   * @param {Inputs<A, R>} inputs
   * @param {(snapshot: Snapshot<R>) => void} publish
   */
  constructor(inputs, publish) {
    this.inputs = inputs;
    this.publish = publish;
  }

  /**
   * @param {{ error: unknown, retry: () => void } | null} [problem]
   * @returns {Snapshot<R>}
   */
  snapshot(problem = null) {
    const { answered, rows, at, total, toward, turned, reading } = this;
    return { answered, rows, at, total, toward, turned, reading, problem };
  }

  /**
   * @param {number} at
   * @param {AbortSignal} signal
   */
  fetch(at, signal) {
    const { read, ask, page } = this.inputs;
    const order = this.sort.descending ? "desc" : "asc";
    return read(
      { ...ask, sort: this.sort.key, order, offset: (at - 1) * page, limit: page },
      signal,
    );
  }

  // Rows not shown twice: one that moved to the next page as the page was
  // read
  /** @param {readonly R[]} list */
  unique(list) {
    const { rowKey } = this.inputs;
    const seen = new Set();
    return list.filter((row) => {
      const id = rowKey(row);
      if (seen.has(id)) return false;
      seen.add(id);
      return true;
    });
  }

  /**
   * @param {A} answer
   * @param {number} at
   * @param {boolean} turned
   */
  shown(answer, at, turned) {
    const { pending, onAnswer, rowsOf } = this.inputs;
    this.rows = this.unique(rowsOf(answer));
    this.at = at;
    this.total = answer.total;
    this.answered = true;
    this.toward = 0;
    if (turned) this.turned += 1;
    this.reading = pending !== null && pending.count(answer) > 0 && this.tries < pending.tries;
    this.publish(this.snapshot());
    if (onAnswer) onAnswer(answer, this.reading);
    clearTimeout(this.timer);
    if (this.reading) {
      this.tries += 1;
      this.timer = window.setTimeout(() => this.reload(), PENDING_EVERY);
    }
  }

  /** @param {(signal: AbortSignal) => Promise<void>} work */
  async run(work) {
    try {
      await this.requests.run(work);
    } catch (error) {
      if (error instanceof Locked) {
        goLocked();
        return;
      }
      this.toward = 0;
      this.reading = false;
      this.publish(this.snapshot({ error, retry: () => this.run(work) }));
    }
  }

  // A page, read, or the last there is of one past it: of a link to a
  // page that a narrower query or fewer rows no longer has. turned: as
  // the reader turned to it
  /**
   * @param {number} at
   * @param {boolean} [turned]
   */
  show(at, turned = false) {
    return this.run(async (signal) => {
      let answer = await this.fetch(at, signal);
      const last = pagesOf(answer.total, this.inputs.page);
      if (at > last) answer = await this.fetch(last, signal);
      if (!signal.aborted) this.shown(answer, Math.min(at, last), turned);
    });
  }

  // A new query, from the page given, read again for what is still being
  // read as many times as the first query was
  refresh(at = 1) {
    this.tries = 0;
    clearTimeout(this.timer);
    return this.show(at);
  }

  /**
   * The rows in another order, from the first page
   * @param {string} key
   * @param {boolean} descending
   */
  sorted(key, descending) {
    this.sort = { key, descending };
    return this.show(1);
  }

  /** @param {number} at */
  turn(at) {
    const to = Math.min(Math.max(at, 1), pagesOf(this.total, this.inputs.page));
    if (to === (this.toward || this.at)) return;
    this.toward = to;
    this.publish(this.snapshot());
    this.show(to, true);
  }

  // The page shown, read again as its rows may have changed, unless
  // another is on its way
  reload() {
    if (!this.requests.busy) this.show(this.at);
  }

  stop() {
    clearTimeout(this.timer);
    this.requests.stop();
  }
}

/**
 * Of a list whose page was turned from under it, its top brought into
 * view where it is above it, in the box it scrolls in or the page
 * @param {HTMLElement} list
 */
function backToTop(list) {
  const box = scrollerOf(list);
  const top = box
    ? box.getBoundingClientRect().top
    : Number.parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop) || 0;
  if (list.getBoundingClientRect().top < top) list.scrollIntoView({ block: "start" });
}

/**
 * The pages of a list to turn to, under it: those around the one shown
 * (see pageSpan), the one before and the one after, which n and p press
 * (see app.js), and the rows of the one shown of how many
 * @param {{ at: number, toward: number, total: number, page: number, onTurn: (at: number) => void }} props
 */
function Pager({ at, toward, total, page, onTurn }) {
  const last = pagesOf(total, page);
  if (last < 2) return null;
  const now = toward || at;
  const from = (at - 1) * page + 1;
  const to = Math.min(at * page, total);
  /**
   * @param {"previous" | "next"} way
   * @param {number} next
   * @param {string} glyph
   */
  const step = (way, next, glyph) =>
    h(
      "button",
      {
        class: "seg pager__step",
        type: "button",
        "data-turn": way,
        "aria-label": `${way} page`,
        title: `${way} page, ${way === "next" ? "n" : "p"}`,
        disabled: next < 1 || next > last,
        onClick: () => onTurn(next),
      },
      glyph,
    );
  return h(
    "nav",
    { class: "pager", "aria-label": "pages" },
    h(
      "span",
      { class: "log-status" },
      `${fmt.count(from)}-${fmt.count(to)} of ${fmt.count(total)}`,
    ),
    h(
      "div",
      { class: "segs" },
      step("previous", now - 1, "‹"),
      pageSpan(now, last).map((one, place) =>
        one === null
          ? h("span", { key: `gap${place}`, class: "seg pager__gap", "aria-hidden": "true" }, "…")
          : h(
              "button",
              {
                key: one,
                class: "seg pager__page",
                type: "button",
                "aria-label": `page ${fmt.count(one)}`,
                "aria-current": one === now ? "page" : undefined,
                onClick: () => onTurn(one),
              },
              fmt.count(one),
            ),
      ),
      step("next", now + 1, "›"),
    ),
  );
}

/**
 * read(asked, signal): a page of the list as the API answers it. ask:
 * what the page asks of it now, its query as the API takes it, a new one
 * reading the list anew. rowsOf(answer): the rows of an answer.
 * onAnswer(answer, reading): told of each answer, and whether it is still
 * being read. page: how many rows a page holds. pageKey: the name the
 * page shown is kept under in the link, of a list beside another.
 * reloads: a count the page raises to have the page shown read again as
 * it is. The rest is the table's, see DataTable.
 * @template {Counts} A, R
 * @typedef {Omit<TableProps<R>, "rows" | "onSort" | "empty"> & {
 *   read: (asked: Query, signal: AbortSignal) => Promise<A>,
 *   ask: Query,
 *   rowsOf: (answer: A) => readonly R[],
 *   onAnswer?: (answer: A, reading: boolean) => void,
 *   page?: number,
 *   pageKey?: string,
 *   pending?: Pending<A> | null,
 *   reloads?: number,
 *   empty: ComponentChildren,
 * }} PagedProps
 */

/**
 * @template {Counts} A, R
 * @param {PagedProps<A, R>} props
 */
export function PagedTable({
  read,
  ask,
  rowsOf,
  onAnswer,
  page = PAGE,
  pageKey = "page",
  pending = null,
  reloads = 0,
  empty,
  ...table
}) {
  const [snapshot, setSnapshot] = useState(
    /** @type {Snapshot<R>} */ ({
      answered: false,
      rows: [],
      at: 1,
      total: 0,
      toward: 0,
      turned: 0,
      reading: false,
      problem: null,
    }),
  );
  /** @type {Inputs<A, R>} */
  const inputs = { read, ask, rowsOf, rowKey: table.rowKey, page, pending, onAnswer };
  const [pages] = useState(() => {
    const made = new Pages(inputs, setSnapshot);
    made.sort = { key: table.sortBy ?? "", descending: table.descending ?? true };
    return made;
  });
  pages.inputs = inputs;
  // The page the link opened the list on, its first for each query after
  const opened = useRef(-1);
  if (opened.current < 0) opened.current = currentPage(pageKey);
  const list = useRef(/** @type {HTMLDivElement | null} */ (null));

  useEffect(() => () => pages.stop(), []);
  const asked = JSON.stringify(ask);
  useEffect(() => {
    pages.refresh(opened.current);
    opened.current = 1;
  }, [asked]);
  useEffect(() => {
    if (reloads) pages.reload();
  }, [reloads]);
  const { answered, rows, at, total, toward, turned, reading, problem } = snapshot;
  useEffect(() => {
    if (answered) keepPage(pageKey, at);
  }, [answered, at]);
  useLayoutEffect(() => {
    if (turned && list.current) backToTop(list.current);
  }, [turned]);

  // What is still read: the captures a list is made of, or a page turned
  // to, said only where it takes a while
  const still =
    reading && rows.length ? pending?.label : toward ? `reading page ${fmt.count(toward)}` : null;
  return h(
    "div",
    { class: "paged", ref: list, "data-paged": "", "aria-busy": toward ? "true" : undefined },
    h(
      "div",
      null,
      answered
        ? dataTable({
            ...table,
            rows,
            empty: reading && pending ? h(Loading, { label: pending.label }) : empty,
            onSort: (key, descending) => pages.sorted(key, descending),
          })
        : h(Loading, { label: "reading" }),
    ),
    h(
      "div",
      { class: "paged__foot" },
      h(
        "p",
        {
          class: cx("paged__reading", toward > 0 && !reading && "paged__reading--late"),
          role: "status",
        },
        still ? [still, h(Scanner, null)] : null,
      ),
      answered ? h(Pager, { at, toward, total, page, onTurn: (to) => pages.turn(to) }) : null,
    ),
    h(
      "div",
      { class: "paged__problem" },
      problem ? h(ErrorState, { problem: problem.error, retry: problem.retry }) : null,
    ),
  );
}

/**
 * A PagedTable of answers and rows of the types its props say, which h()
 * does not carry through to a component of types of its own
 * @template {Counts} A, R
 * @param {PagedProps<A, R>} props
 */
export function pagedTable(props) {
  /** @type {FunctionComponent<PagedProps<A, R>>} */
  const table = PagedTable;
  return h(table, props);
}
