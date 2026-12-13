// A table read from the API a page at a time. What it shows is filtered
// and put in order on the server (see queries.py), so a filter or a sort
// is of all there is, not of the rows shown. More rows come with the
// button under it, or, where it is the page's one list, as the end of it
// scrolls into view.

import { h } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import { Latest, Locked } from "../api.js";
import * as fmt from "../format.js";
import { useNearEnd } from "../hooks.js";
import { goLocked } from "../router.js";
import { dataTable } from "./table.js";
import { ErrorState, Loading } from "./ui.js";

/** @import { ComponentChildren, FunctionComponent } from "preact" */
/** @import { Query } from "../api.js" */
/** @import { TableProps } from "./table.js" */

// The most rows the API gives at once, see MOST_PAGE of api.py
const MOST_PAGE = 500;
// How often a list is read again while the server still reads what its
// rows are made of
const PENDING_EVERY = 2500;

/**
 * How many rows of how many a list shows, all of them as one count, and
 * of how many there are when a query left some out: "100/873 sessions,
 * of 1,204". Without a name for them, the counts alone.
 * @param {number} shown
 * @param {number} total
 * @param {number} all
 * @param {string} [one]
 * @param {string} [many]
 */
export function shownOf(shown, total, all, one = "", many = one ? `${one}s` : "") {
  const name = one ? ` ${total === 1 ? one : many}` : "";
  const counted =
    shown >= total
      ? `${fmt.count(total)}${name}`
      : `${fmt.count(shown)}/${fmt.count(total)}${name}`;
  return total === all ? counted : `${counted}, of ${fmt.count(all)}`;
}

/** @typedef {{ total: number, all: number }} Counts */

/**
 * Of a list the server fills in as it reads in the background: how many
 * of what an answer is made of are not read yet, how many times a query
 * is read again for them, and what an empty list says meanwhile
 * @template {Counts} A
 * @typedef {{ count: (answer: A) => number, tries: number, label: string }} Pending
 */

/**
 * What the table shows: its rows, whether more are there, whether the
 * server is still reading what they are made of, and what went wrong
 * with the latest request, with a way to try it again
 * @template R
 * @typedef {{ answered: boolean, rows: readonly R[], more: boolean, reading: boolean, problem: { error: unknown, retry: () => void } | null }} Snapshot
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
 * @property {number} first
 * @property {Pending<A> | null} pending
 * @property {((answer: A, shown: number, reading: boolean) => void) | undefined} onAnswer
 */

// The requests of a list, one at a time, and the rows they came to: told
// to the table as a snapshot after each answer
/**
 * @template {Counts} A, R
 */
class Pages {
  /** @type {readonly R[]} */
  rows = [];
  // Whether an answer came, to show the table from then on
  answered = false;
  next = 0;
  total = 0;
  sort = { key: "", descending: true };
  // How many times the query was read again for what is still read
  tries = 0;
  // Whether the latest request failed: no more is asked for by itself
  // until it is tried again, or a new query answers
  failed = false;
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
   * @param {number} offset
   * @param {number} limit
   * @param {AbortSignal} signal
   */
  fetch(offset, limit, signal) {
    const { read, ask } = this.inputs;
    const order = this.sort.descending ? "desc" : "asc";
    return read({ ...ask, sort: this.sort.key, order, offset, limit }, signal);
  }

  // Rows not shown twice: one that moved to a later page as others came
  /**
   * @param {readonly R[]} list
   * @param {Set<string>} [seen]
   */
  unique(list, seen = new Set()) {
    const { rowKey } = this.inputs;
    return list.filter((row) => {
      const id = rowKey(row);
      if (seen.has(id)) return false;
      seen.add(id);
      return true;
    });
  }

  /**
   * @param {A} answer
   * @param {readonly R[]} got
   * @param {number} offset
   * @param {boolean} fresh
   */
  shown(answer, got, offset, fresh) {
    const { pending, onAnswer, rowKey } = this.inputs;
    this.rows = fresh
      ? this.unique(got)
      : [...this.rows, ...this.unique(got, new Set(this.rows.map(rowKey)))];
    this.next = offset + got.length;
    this.total = answer.total;
    this.answered = true;
    this.failed = false;
    const reading = pending !== null && pending.count(answer) > 0 && this.tries < pending.tries;
    this.publish({
      answered: true,
      rows: this.rows,
      more: this.next < this.total,
      reading,
      problem: null,
    });
    if (onAnswer) onAnswer(answer, this.rows.length, reading);
    clearTimeout(this.timer);
    if (reading) {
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
      this.failed = true;
      this.publish({
        answered: this.answered,
        rows: this.rows,
        more: this.next < this.total,
        reading: false,
        problem: { error, retry: () => this.run(work) },
      });
    }
  }

  // A new query: its first page, read again for what is still being read
  // as many times as the first query was
  refresh() {
    this.tries = 0;
    clearTimeout(this.timer);
    return this.run(async (signal) => {
      const answer = await this.fetch(0, this.inputs.first, signal);
      if (!signal.aborted) this.shown(answer, this.inputs.rowsOf(answer), 0, true);
    });
  }

  // The page after those shown, unless the list is being read. asked:
  // whether the reader asked for it, as the end coming into view does not
  // after the latest request failed
  more(asked = false) {
    if ((this.failed && !asked) || this.requests.busy || this.next >= this.total) return;
    const offset = this.next;
    this.run(async (signal) => {
      const answer = await this.fetch(offset, this.inputs.page, signal);
      if (!signal.aborted) this.shown(answer, this.inputs.rowsOf(answer), offset, false);
    });
  }

  // The same query, as many rows as are shown, a page of MOST_PAGE at a
  // time, and put in their place at once: of a list that changed
  reload() {
    const want = Math.max(this.inputs.first, this.next);
    return this.run(async (signal) => {
      const { rowsOf } = this.inputs;
      let answer = await this.fetch(0, Math.min(MOST_PAGE, want), signal);
      let got = rowsOf(answer);
      while (got.length < want && got.length < answer.total) {
        const further = await this.fetch(
          got.length,
          Math.min(MOST_PAGE, want - got.length),
          signal,
        );
        const extra = rowsOf(further);
        if (!extra.length) break;
        got = [...got, ...extra];
        answer = further;
      }
      if (!signal.aborted) this.shown(answer, got, 0, true);
    });
  }

  stop() {
    clearTimeout(this.timer);
    this.requests.stop();
  }
}

/**
 * read(asked, signal): a page of the list as the API answers it. ask:
 * what the page asks of it now, its query as the API takes it, a new one
 * reading the list anew. rowsOf(answer): the rows of an answer.
 * onAnswer(answer, shown, reading): told of each answer, with how many
 * rows are shown and whether it is still being read. page: how many rows
 * each read asks for, first: of the first, page unless told. endless:
 * more rows as the end of the list comes into view. reloads: a count the page
 * raises to have the list read again as it is. The rest is the table's,
 * see DataTable.
 * @template {Counts} A, R
 * @typedef {Omit<TableProps<R>, "rows" | "onSort" | "empty"> & {
 *   read: (asked: Query, signal: AbortSignal) => Promise<A>,
 *   ask: Query,
 *   rowsOf: (answer: A) => readonly R[],
 *   onAnswer?: (answer: A, shown: number, reading: boolean) => void,
 *   page?: number,
 *   first?: number,
 *   endless?: boolean,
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
  page = 100,
  first = page,
  endless = false,
  pending = null,
  reloads = 0,
  empty,
  ...table
}) {
  const [snapshot, setSnapshot] = useState(
    /** @type {Snapshot<R>} */ ({
      answered: false,
      rows: [],
      more: false,
      reading: false,
      problem: null,
    }),
  );
  /** @type {Inputs<A, R>} */
  const inputs = { read, ask, rowsOf, rowKey: table.rowKey, page, first, pending, onAnswer };
  const [pages] = useState(() => {
    const made = new Pages(inputs, setSnapshot);
    made.sort = { key: table.sortBy ?? "", descending: table.descending ?? true };
    return made;
  });
  pages.inputs = inputs;
  const end = useRef(/** @type {HTMLDivElement | null} */ (null));

  useEffect(() => () => pages.stop(), []);
  const asked = JSON.stringify(ask);
  useEffect(() => {
    pages.refresh();
  }, [asked]);
  useEffect(() => {
    if (reloads) pages.reload();
  }, [reloads]);
  useNearEnd(end, () => {
    if (endless) pages.more();
  });

  const { answered, rows, more, reading, problem } = snapshot;
  return h(
    "div",
    { class: "paged" },
    h(
      "div",
      null,
      answered
        ? dataTable({
            ...table,
            rows,
            empty: reading && pending ? h(Loading, { label: pending.label }) : empty,
            onSort: (key, descending) => {
              pages.sort = { key, descending };
              pages.reload();
            },
          })
        : h(Loading, { label: "reading" }),
    ),
    h(
      "div",
      { class: "paged__problem" },
      problem ? h(ErrorState, { problem: problem.error, retry: problem.retry }) : null,
    ),
    endless ? h("div", { ref: end, class: "log-sentinel", "aria-hidden": "true" }) : null,
    h(
      "button",
      {
        class: "btn btn--sm paged__more",
        type: "button",
        hidden: !more,
        onClick: () => pages.more(true),
      },
      "more",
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
