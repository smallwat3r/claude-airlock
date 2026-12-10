// A table whose columns sort, each by a value of its own. Rows that lead
// somewhere are links, in the cell of the column marked link (the first
// without one), the whole row takes a click, and j and k move between
// them (see app.js). Each row is kept by its key: a filter, a sort or new
// rows move the rows there are, and the row the reader is on keeps the
// focus. With onSort, the rows are shown in the order given, and a column
// chosen is told to it, for the server to put them in order (see
// PagedTable).

import { h } from "preact";
import { useLayoutEffect, useMemo, useRef, useState } from "preact/hooks";
import { cx } from "../dom.js";
import { go } from "../router.js";

/** @import { ComponentChildren, FunctionComponent } from "preact" */

/**
 * A column. cell: what a row shows in it. sort: what the column puts
 * rows in order by, the row's value of its id by default. numeric:
 * figures, the largest first; text: words, a to z first. link: the cell
 * a row's link is in. sortable: false for one that does not sort.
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
 * @property {(row: R) => string} [rowHref]
 * @property {(row: R) => string | false | null | undefined} [rowClass]
 * @property {string} [caption]
 * @property {ComponentChildren} [empty] What the table says with no row
 * @property {boolean} [compact]
 * @property {(key: string, descending: boolean) => void} [onSort]
 */

/** @typedef {string | number | boolean | null | undefined} SortValue */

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
 * What a click on a row that leads somewhere does: go there, unless it
 * was on a link or a button of the row, or ended a selection of its text
 * @param {string} href
 */
export const rowClick = (href) => (/** @type {MouseEvent} */ event) => {
  const target = /** @type {Element} */ (event.target);
  if (target.closest("a, button") || window.getSelection()?.toString()) return;
  go(href);
};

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
}) {
  const [order, setOrder] = useState({ key: sortBy ?? columns[0]?.id ?? "", down: descending });
  const body = useRef(/** @type {HTMLTableSectionElement | null} */ (null));
  const linkAt = Math.max(
    0,
    columns.findIndex((column) => column.link),
  );

  const shown = useMemo(() => {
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

  // The row the reader was on, moved or made again, keeps the focus
  const wasFocused = focusedRow(body.current);
  useLayoutEffect(() => {
    const element = body.current;
    if (wasFocused === null || !element || element.contains(document.activeElement)) return;
    const again = Array.from(element.rows).find((row) => row.dataset.key === wasFocused);
    again?.querySelector(/** @type {"a"} */ ("a[href], button"))?.focus({ preventScroll: true });
  });

  /** @param {Column<R>} column */
  const choose = (column) => {
    const down =
      order.key === column.id ? !order.down : column.numeric !== false && column.text !== true;
    setOrder({ key: column.id, down });
    if (onSort) onSort(column.id, down);
  };

  /** @param {R} row */
  const rowOf = (row) => {
    const key = rowKey(row);
    const href = rowHref ? rowHref(row) : null;
    return h(
      "tr",
      {
        key,
        class: cx(href && "row-link", rowClass && rowClass(row)) || undefined,
        "data-key": key,
        "data-row": href ? "" : undefined,
        onClick: href ? rowClick(href) : undefined,
      },
      columns.map((column, at) => {
        const content = column.cell(row);
        return h(
          "td",
          { class: cx(column.numeric && "num", column.className) || undefined },
          at === linkAt && href ? h("a", { class: "row-link__anchor", href }, content) : content,
        );
      }),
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
          : h("tr", null, h("td", { colSpan: columns.length, class: "table__empty" }, empty)),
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
