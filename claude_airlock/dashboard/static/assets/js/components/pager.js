// The pages of a list to turn to, under it: of one read from the API a
// page at a time (see PagedTable) or of one the page holds whole and
// shows a page at a time (see useHeldPages), alike, n and p turning them
// (see app.js).

import { h } from "preact";
import { useLayoutEffect, useRef, useState } from "preact/hooks";
import { scrollerOf } from "../dom.js";
import * as fmt from "../format.js";

/** @import { ComponentChildren, RefObject } from "preact" */

// How many rows a page holds unless told
export const PAGE = 50;
// The pages named either side of the one shown, see pageSpan
const AROUND = 1;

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

/**
 * Of a list whose page was turned from under it, its top brought into
 * view where it is above it, in the box it scrolls in or the page
 * @param {HTMLElement} list
 */
export function backToTop(list) {
  const box = scrollerOf(list);
  const top = box
    ? box.getBoundingClientRect().top
    : Number.parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop) || 0;
  if (list.getBoundingClientRect().top < top) list.scrollIntoView({ block: "start" });
}

/**
 * The pages of a list to turn to, under it: those around the one shown
 * (see pageSpan), the one before and the one after, which n and p press
 * (see app.js), and the rows of the one shown of how many. toward: the
 * page turned to and not shown yet, 0 for none. of: what the list is,
 * which names its pages among those of others. Nothing for a list of one
 * page.
 * @param {{ at: number, toward?: number, total: number, page: number, onTurn: (at: number) => void, of?: string }} props
 */
export function Pager({ at, toward = 0, total, page, onTurn, of }) {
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
    { class: "pager", "aria-label": of ? `pages of ${of}` : "pages" },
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
 * @typedef {object} HeldPages
 * @property {RefObject<HTMLElement>} list What holds the list, marked
 *   data-paged, whose top is brought back into view as a page is turned
 * @property {number} from The first of the items of the page shown
 * @property {number} most How many a page holds
 * @property {ComponentChildren} pager The pages to turn to, none of a
 *   list of one page
 * @property {() => void} reset Back to the first page
 */

/**
 * A list of total items the page holds whole, shown a page at a time: as
 * many pages as PagedTable would read of the API, the same buttons to
 * turn them. The page shown stays the last there is as the list gets
 * shorter. of: what the list is, see Pager.
 * @param {number} total
 * @param {number} [page]
 * @param {string} [of]
 * @returns {HeldPages}
 */
export function useHeldPages(total, page = PAGE, of) {
  const [at, setAt] = useState(1);
  const [turned, setTurned] = useState(0);
  const list = useRef(/** @type {HTMLElement | null} */ (null));
  const last = pagesOf(total, page);
  const shown = Math.min(at, last);
  useLayoutEffect(() => {
    if (turned && list.current) backToTop(list.current);
  }, [turned]);
  /** @param {number} to */
  const turn = (to) => {
    setAt(Math.min(Math.max(to, 1), last));
    setTurned((was) => was + 1);
  };
  return {
    list: /** @type {RefObject<HTMLElement>} */ (list),
    from: (shown - 1) * page,
    most: page,
    pager: h(Pager, { at: shown, total, page, onTurn: turn, of }),
    reset: () => setAt(1),
  };
}
