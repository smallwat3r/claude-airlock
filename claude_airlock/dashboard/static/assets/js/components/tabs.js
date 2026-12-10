// Tabs, as the ARIA pattern has them: arrows move between them, the panel
// follows the selection. cards: each tab a card that says what its panel
// holds, an item's detail under its label and count, in its tone.

import { h } from "preact";
import { useId, useRef, useState } from "preact/hooks";
import { cx } from "../dom.js";
import * as fmt from "../format.js";

/** @import { ComponentChildren } from "preact" */
/** @import { Tone } from "./ui.js" */

/**
 * A tab and its panel. keep: a panel drawn once shown, and kept hidden
 * while another tab is, for what the reader did in it to stay.
 * @typedef {object} TabItem
 * @property {string} id
 * @property {string} label
 * @property {number | null} [count] None for a count not known
 * @property {string} [detail]
 * @property {Tone | null} [tone]
 * @property {boolean} [keep]
 * @property {() => ComponentChildren} render
 */

// The keys that move between the tabs, by how far
const MOVES = { ArrowRight: 1, ArrowLeft: -1 };

/**
 * The place of the tab a page opens on: the one named, the first for a
 * name none of them has
 * @param {readonly Pick<TabItem, "id">[]} items
 * @param {string | undefined} named
 */
export const tabAt = (items, named) =>
  Math.max(
    0,
    items.findIndex((item) => item.id === named),
  );

/**
 * The tab named initial is selected at first, the first without one.
 * onSelect(id): told of each tab the reader chooses, the first as none.
 * @param {{ items: readonly TabItem[], label: string, cards?: boolean, initial?: string, onSelect?: (id: string) => void }} props
 */
export function Tabs({ items, label, cards = false, initial, onSelect }) {
  const base = useId();
  const [current, setCurrent] = useState(() => tabAt(items, initial));
  // The tabs of panels kept, once shown
  const [shown, setShown] = useState(() => new Set([items[current]?.id]));
  const heads = useRef(/** @type {(HTMLButtonElement | null)[]} */ ([]));
  const tabId = (/** @type {number} */ at) => `${base}-tab-${at}`;

  /**
   * @param {number} at
   * @param {boolean} [focus]
   */
  const select = (at, focus = false) => {
    const item = items[at];
    if (!item) return;
    setCurrent(at);
    if (onSelect) onSelect(at === 0 ? "" : item.id);
    if (item.keep && !shown.has(item.id)) setShown(new Set([...shown, item.id]));
    if (focus) heads.current[at]?.focus();
  };

  /** @param {KeyboardEvent} event */
  const onKeyDown = (event) => {
    const last = items.length - 1;
    if (event.key in MOVES) {
      event.preventDefault();
      const step = MOVES[/** @type {keyof typeof MOVES} */ (event.key)];
      select((current + step + items.length) % items.length, true);
    } else if (event.key === "Home") {
      event.preventDefault();
      select(0, true);
    } else if (event.key === "End") {
      event.preventDefault();
      select(last, true);
    }
  };

  /** @param {TabItem} item */
  const counted = (item) => {
    const known = item.count !== undefined && item.count !== null;
    // A card keeps the line of its count, empty, for its label to stand
    // where those of the others do
    return h(
      "span",
      { class: "tab__count", hidden: !known && !cards },
      known ? fmt.count(item.count) : cards ? "\u00a0" : "",
    );
  };

  return h(
    "div",
    { class: "tabs-root" },
    h(
      "div",
      { class: cx("tabs", cards && "tabs--cards"), role: "tablist", "aria-label": label },
      items.map((item, at) => {
        const on = at === current;
        return h(
          "button",
          {
            key: item.id,
            ref: (/** @type {HTMLButtonElement | null} */ element) => {
              heads.current[at] = element;
            },
            class: "tab",
            role: "tab",
            type: "button",
            id: tabId(at),
            "aria-selected": on ? "true" : "false",
            "aria-controls": on ? `${tabId(at)}-panel` : undefined,
            tabIndex: on ? 0 : -1,
            onClick: () => select(at),
            onKeyDown,
          },
          cards
            ? h(
                "span",
                { class: "tab__head" },
                h("span", { class: "tab__label" }, item.label),
                counted(item),
              )
            : [item.label, counted(item)],
          cards
            ? h(
                "span",
                { class: cx("tab__detail", item.tone && `tab__detail--${item.tone}`) },
                item.detail || "\u00a0",
              )
            : null,
        );
      }),
    ),
    h(
      "div",
      { class: "tab-panels" },
      items.map((item, at) => {
        const on = at === current;
        if (!on && !(item.keep && shown.has(item.id))) return null;
        return h(
          "div",
          {
            key: item.id,
            class: "tab-panel",
            role: "tabpanel",
            id: `${tabId(at)}-panel`,
            "aria-labelledby": tabId(at),
            tabIndex: 0,
            hidden: !on,
          },
          item.render(),
        );
      }),
    ),
  );
}
