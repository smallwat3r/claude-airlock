// A table whose columns sort, each by a value of its own. Rows that lead
// somewhere are links, in the cell of the column marked link (the first
// without one), the whole row takes a click, and j and k move between
// them (see app.js). Each row is kept by its key: a filter, a sort or new
// rows move the rows there are, and the row the reader is on keeps the
// focus. With onSort, the rows are shown in the order given, and a column
// chosen is told to it, for the server to put them in order (see
// PagedTable). With detail, each row has a chevron that opens it on all it
// holds, in a row of its own under it, as wide as the table: what its
// cells cut short or count, whole and wrapped. A row that leads nowhere
// opens on a click anywhere on it too. With most, only so many of the
// rows are shown, from the one at from in the order chosen: a page of
// them, see useHeldPages.

import { Fragment, h } from "preact";
import { useLayoutEffect, useMemo, useRef, useState } from "preact/hooks";
import { cx, rowTarget } from "../dom.js";
import { go } from "../router.js";
import { useHeldPages } from "./pager.js";
import { RowToggle, useFirst, useOpenRows } from "./ui.js";

/** @import { ComponentChildren, FunctionComponent } from "preact" */

/**
 * A column. cell: what a row shows in it. sort: what the column puts
 * rows in order by, the row's value of its id by default. numeric:
 * figures, the largest first; text: words, a to z first. link: the cell
 * a row's link is in. sortable: false for one that does not sort. data:
 * what it shows is data, drawn as figures are (hosts, paths, commands,
 * times, ids), not words of the page.
 * @template R
 * @typedef {object} Column
 * @property {string} id
 * @property {string} label
 * @property {(row: R) => ComponentChildren} cell
 * @property {(row: R) => SortValue} [sort]
 * @property {boolean} [numeric]
 * @property {boolean} [text]
 * @property {boolean} [link]
 * @property {boolean} [sortable]
 * @property {boolean} [data]
 * @property {string} [className]
 */

/**
 * @template R
 * @typedef {object} TableProps
 * @property {readonly Column<R>[]} columns
 * @property {readonly R[]} rows
 * @property {(row: R) => string} rowKey
 * @property {string} [sortBy]
 * @property {boolean} [descending]
 * @property {(row: R) => string | null} [rowHref] Where a row leads, null
 *   for one that leads nowhere
 * @property {(row: R) => string | false | null | undefined} [rowClass]
 * @property {string} [caption]
 * @property {ComponentChildren} [empty] What the table says with no row
 * @property {boolean} [compact]
 * @property {(key: string, descending: boolean) => void} [onSort]
 * @property {(key: string, descending: boolean) => void} [onOrder] Told of
 *   a column chosen of rows it puts in order itself
 * @property {(row: R) => ComponentChildren} [detail] All a row holds, shown
 *   under it once opened
 * @property {number} [most] How many rows are shown, the first in the order
 *   chosen, all by default
 * @property {number} [from] Where in that order the rows shown start
 * @property {readonly string[]} [openFirst] The rows open at first, by
 *   their keys
 */

/** @typedef {string | number | boolean | null | undefined} SortValue */

/**
 * How gravely what a row is of went wrong, in the colour said of it
 * @typedef {"critical" | "serious" | "warning"} Gravity
 */

/**
 * The classes of a row that went wrong, none for one that did not: the
 * bar on its left and the tint under it, of its gravity
 * @param {Gravity | null} gravity
 */
export const wrongRow = (gravity) => (gravity ? `row--wrong row--${gravity}` : null);

/**
 * @param {SortValue} value
 * @returns {value is null | undefined | ""}
 */
const absent = (value) => value === null || value === undefined || value === "";

/**
 * Rows without a value stay last, whichever way it sorts
 * @param {SortValue} left
 * @param {SortValue} right
 * @param {boolean} down
 */
function compare(left, right, down) {
  if (left === right) return 0;
  if (absent(left)) return 1;
  if (absent(right)) return -1;
  const before =
    typeof left === "string" || typeof right === "string"
      ? String(left) < String(right)
      : Number(left) < Number(right);
  const order = before ? -1 : 1;
  return down ? -order : order;
}

/**
 * What a click on a row does: act, unless it was on a link or a button of
 * the row, in what it opened on (data-detail), or ended a selection of
 * its text
 * @param {() => void} act
 */
export const onRow = (act) => (/** @type {MouseEvent} */ event) => {
  const target = /** @type {Element} */ (event.target);
  if (target.closest("a, button, [data-detail]") || window.getSelection()?.toString()) return;
  act();
};

/**
 * What a click on a row that leads somewhere does: go there, see onRow
 * @param {string} href
 */
export const rowClick = (href) => onRow(() => go(href));

/**
 * The row of the focus, by its key, while it is in the table's body
 * @param {HTMLElement | null} body
 */
function focusedRow(body) {
  const focused = document.activeElement;
  if (!body || !focused || !body.contains(focused)) return null;
  return focused.closest("tr")?.dataset.key ?? null;
}

/**
 * What a row opens on, a row of its own under it, as wide as what is seen
 * of the table
 * @param {{ columns: number, tone?: string | false | null, children?: ComponentChildren }} props
 */
export function DetailRow({ columns, tone, children }) {
  return h(
    "tr",
    { class: cx("row-detail", tone), "data-detail": "" },
    h("td", { colSpan: columns }, h("div", { class: "row-detail__body" }, children)),
  );
}

/**
 * @template R
 * @param {TableProps<R>} props
 */
export function DataTable({
  columns,
  rows,
  rowKey,
  sortBy,
  descending = true,
  rowHref,
  rowClass,
  caption,
  empty = "nothing here yet",
  compact = false,
  onSort,
  onOrder,
  detail,
  most,
  from = 0,
  openFirst,
}) {
  const opened = useOpenRows(openFirst);
  const [order, setOrder] = useState({ key: sortBy ?? columns[0]?.id ?? "", down: descending });
  const body = useRef(/** @type {HTMLTableSectionElement | null} */ (null));
  const linkAt = Math.max(
    0,
    columns.findIndex((column) => column.link),
  );

  const sorted = useMemo(() => {
    if (onSort) return rows;
    const column = columns.find((each) => each.id === order.key) ?? columns[0];
    if (!column) return rows;
    const value =
      column.sort ??
      ((/** @type {R} */ row) => /** @type {Record<string, SortValue>} */ (row)[column.id]);
    return rows
      .map((row) => /** @type {const} */ ([value(row), row]))
      .sort(([left], [right]) => compare(left, right, order.down))
      .map(([, row]) => row);
  }, [rows, columns, order, onSort]);
  const shown = most === undefined ? sorted : sorted.slice(from, from + Math.max(0, most));

  // The row the reader was on, moved or made again, keeps the focus
  const wasFocused = focusedRow(body.current);
  useLayoutEffect(() => {
    const element = body.current;
    if (wasFocused === null || !element || element.contains(document.activeElement)) return;
    const again = Array.from(element.rows).find((row) => row.dataset.key === wasFocused);
    if (again) rowTarget(again)?.focus({ preventScroll: true });
  });

  /** @param {Column<R>} column */
  const choose = (column) => {
    const down =
      order.key === column.id ? !order.down : column.numeric !== false && column.text !== true;
    setOrder({ key: column.id, down });
    if (onSort) onSort(column.id, down);
    if (onOrder) onOrder(column.id, down);
  };

  /** @param {R} row */
  const rowOf = (row) => {
    const key = rowKey(row);
    const href = rowHref ? rowHref(row) : null;
    const tone = rowClass ? rowClass(row) : null;
    const open = detail ? opened.open.has(key) : false;
    const cells = columns.map((column, at) => {
      const content = column.cell(row);
      return h(
        "td",
        {
          class: cx(column.numeric && "num", column.data && "data", column.className) || undefined,
        },
        at === linkAt && href ? h("a", { class: "row-link__anchor", href }, content) : content,
      );
    });
    const shownRow = h(
      "tr",
      {
        key,
        class:
          cx(href ? "row-link" : detail && "row-opens", tone, open && "row--open") || undefined,
        "data-key": key,
        "data-row": href || detail ? "" : undefined,
        onClick: href ? rowClick(href) : detail ? onRow(() => opened.toggle(key)) : undefined,
      },
      detail
        ? [
            h(
              "td",
              { class: "cell-toggle" },
              h(RowToggle, { open, onToggle: () => opened.toggle(key) }),
            ),
            ...cells,
          ]
        : cells,
    );
    if (!detail) return shownRow;
    // The same keyed fragment open or not, its first row kept as it opens,
    // and the focus on its arrow with it
    return h(
      Fragment,
      { key },
      shownRow,
      open ? h(DetailRow, { columns: columns.length + 1, tone }, detail(row)) : null,
    );
  };

  return h(
    "div",
    { class: "table-wrap" },
    h(
      "table",
      { class: cx("table", compact && "table--compact") },
      caption ? h("caption", { class: "visually-hidden" }, caption) : null,
      h(
        "thead",
        null,
        h(
          "tr",
          null,
          detail
            ? h(
                "th",
                { scope: "col", class: "cell-toggle" },
                h("span", { class: "visually-hidden" }, "open"),
              )
            : null,
          columns.map((column) => {
            const className = cx(column.numeric && "num", column.className) || undefined;
            if (column.sortable === false)
              return h("th", { scope: "col", class: className }, column.label);
            const active = column.id === order.key;
            return h(
              "th",
              {
                scope: "col",
                class: className,
                "aria-sort": active ? (order.down ? "descending" : "ascending") : "none",
              },
              h(
                "button",
                {
                  class: cx("th-sort", active && "th-sort--active"),
                  type: "button",
                  onClick: () => choose(column),
                },
                column.label,
                h(
                  "span",
                  { class: "th-sort__arrow", "aria-hidden": "true" },
                  active ? (order.down ? "↓" : "↑") : "",
                ),
              ),
            );
          }),
        ),
      ),
      h(
        "tbody",
        { ref: body },
        shown.length
          ? shown.map(rowOf)
          : h(
              "tr",
              null,
              h("td", { colSpan: columns.length + (detail ? 1 : 0), class: "table__empty" }, empty),
            ),
      ),
    ),
  );
}

/**
 * A DataTable of rows of the type its props say, which h() does not carry
 * through to a component of a type of its own
 * @template R
 * @param {TableProps<R>} props
 */
export function dataTable(props) {
  /** @type {FunctionComponent<TableProps<R>>} */
  const table = DataTable;
  return h(table, props);
}

/**
 * A DataTable of its first rows, in the order the reader chose, as many as
 * first, under a button that shows all of them a page at a time, or that
 * many again
 * @template R
 * @param {{ table: TableProps<R>, first: number }} props
 */
function FirstRows({ table, first }) {
  const { list, from, most, more, reset } = useFirst(table.rows.length, first, "paged__more");
  return h(
    "div",
    { class: "paged", ref: list, "data-paged": "" },
    dataTable({ ...table, from, most, onOrder: reset }),
    more,
  );
}

/**
 * A DataTable of rows of the type its props say, its first rows alone at
 * first, see FirstRows
 * @template R
 * @param {TableProps<R>} table
 * @param {number} first
 */
export function firstRows(table, first) {
  /** @type {FunctionComponent<{ table: TableProps<R>, first: number }>} */
  const shown = FirstRows;
  return h(shown, { table, first });
}

/**
 * A DataTable of rows the page holds whole, a page at a time where they
 * are more than one, see useHeldPages: in the order the reader chose, the
 * first page again once another is chosen
 * @template R
 * @param {{ table: TableProps<R> }} props
 */
function HeldRows({ table }) {
  const { list, from, most, pager, reset } = useHeldPages(
    table.rows.length,
    undefined,
    table.caption,
  );
  return h(
    "div",
    { class: "paged", ref: list, "data-paged": "" },
    dataTable({ ...table, from, most, onOrder: reset }),
    h("div", { class: "paged__foot" }, pager),
  );
}

/**
 * A DataTable of rows of the type its props say, a page at a time, see
 * HeldRows
 * @template R
 * @param {TableProps<R>} table
 */
export function heldRows(table) {
  /** @type {FunctionComponent<{ table: TableProps<R> }>} */
  const shown = HeldRows;
  return h(shown, { table });
}
