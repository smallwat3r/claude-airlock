// Tabs, as the ARIA pattern has them: arrows move between them, the panel
// follows the selection. A rail down the left of the panel, each tab
// saying what its panel holds: its key, its label and count, and a detail
// in its tone. The rail stays in view under the bar at the top as the
// page scrolls, and the keys 1 to 9 and 0 choose them (see pressTab). On
// a narrow screen the tabs are a grid over the panel, wrapped, never one
// line to scroll along.

import { h } from "preact";
import { useId, useLayoutEffect, useRef, useState } from "preact/hooks";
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
 * @property {boolean} [opensGroup] Set apart from the tab before it
 * @property {() => ComponentChildren} render
 */

// The keys that move between the tabs, by how far: down the rail, and
// along the grid it is on a narrow screen
const MOVES = { ArrowDown: 1, ArrowUp: -1, ArrowRight: 1, ArrowLeft: -1 };
// The keys that choose a tab, the first tab's first
export const TAB_KEYS = /** @type {const} */ (["1", "2", "3", "4", "5", "6", "7", "8", "9", "0"]);
// How far down the window tabs a key chose may be without being brought
// up to the top, of its height
const IN_REACH = 0.6;

/**
 * The key of the tab at a place, none past the tenth
 * @param {number} at
 * @returns {string | null}
 */
export const keyOfTab = (at) => TAB_KEYS[at] ?? null;

/**
 * The place of the tab a key chooses, -1 for a key that chooses none
 * @param {string} key
 */
export const tabOfKey = (key) => TAB_KEYS.indexOf(/** @type {(typeof TAB_KEYS)[number]} */ (key));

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
 * Choose the tab of a page a key names, see pressTabAt. Whether the page
 * has such a tab.
 * @param {ParentNode} page
 * @param {string} key
 */
export const pressTab = (page, key) => pressTabAt(page, tabOfKey(key));

/**
 * Choose the tab of a page at a place, the first at 0, as a click on it
 * would, focused, and the tabs brought up to the top where they are far
 * down the page. Whether the page has such a tab.
 * @param {ParentNode} page
 * @param {number} at
 */
export function pressTabAt(page, at) {
  if (at < 0) return false;
  const list = page.querySelector("[data-tabs]");
  const tab = list?.querySelectorAll(/** @type {"button"} */ ('[role="tab"]'))[at];
  if (!list || !tab) return false;
  tab.click();
  tab.focus({ preventScroll: true });
  const root = list.closest(".tabs-root");
  if (root && root.getBoundingClientRect().top > window.innerHeight * IN_REACH) {
    root.scrollIntoView({ block: "start" });
  }
  return true;
}

/**
 * The tab named initial is selected at first, the first without one.
 * onSelect(id): told of each tab the reader chooses, the first as none.
 * @param {{ items: readonly TabItem[], label: string, initial?: string, onSelect?: (id: string) => void }} props
 */
export function Tabs({ items, label, initial, onSelect }) {
  const base = useId();
  const [current, setCurrent] = useState(() => tabAt(items, initial));
  // The tabs of panels kept, once shown
  const [shown, setShown] = useState(() => new Set([items[current]?.id]));
  const heads = useRef(/** @type {(HTMLButtonElement | null)[]} */ ([]));
  const root = useRef(/** @type {HTMLDivElement | null} */ (null));
  const list = useRef(/** @type {HTMLDivElement | null} */ (null));
  // Where the page was in each kept panel left past its top, whether a
  // tab chosen is still to be scrolled to, and whether to the top of its
  // panel, as one chosen past the top of the panel is
  const scrolls = useRef(/** @type {Map<string, number>} */ (new Map()));
  const moved = useRef(false);
  const upTop = useRef(false);
  const tabId = (/** @type {number} */ at) => `${base}-tab-${at}`;

  // Whether the page is past the top of the panel: the rail stays in view
  // under the bar, lower than where it starts. Never on a narrow screen,
  // where the tabs are over the panel and go up with it
  const past = () => {
    const top = root.current?.getBoundingClientRect().top;
    const rail = list.current?.getBoundingClientRect().top;
    return top !== undefined && rail !== undefined && rail - top > 1;
  };

  /**
   * @param {number} at
   * @param {boolean} [focus]
   */
  const select = (at, focus = false) => {
    const item = items[at];
    if (!item) return;
    const left = items[current];
    const beyond = past();
    if (at !== current) {
      // Where the reader was in a kept panel, if past its top
      if (left?.keep && beyond) scrolls.current.set(left.id, window.scrollY);
      else if (left) scrolls.current.delete(left.id);
      moved.current = true;
      upTop.current = beyond;
    }
    setCurrent(at);
    if (onSelect) onSelect(at === 0 ? "" : item.id);
    if (item.keep && !shown.has(item.id)) setShown(new Set([...shown, item.id]));
    if (focus) heads.current[at]?.focus({ preventScroll: true });
  };

  // A kept panel opens where the reader left it, past its top, and
  // another tab chosen past the top of its panel at that top
  useLayoutEffect(() => {
    if (!moved.current) return;
    moved.current = false;
    const item = items[current];
    const left = item?.keep ? scrolls.current.get(item.id) : undefined;
    if (left !== undefined) window.scrollTo({ top: left });
    else if (upTop.current) root.current?.scrollIntoView({ block: "start" });
  }, [current]);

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

  return h(
    "div",
    { class: "tabs-root", ref: root },
    h(
      "div",
      {
        ref: list,
        class: "tabs",
        role: "tablist",
        "aria-label": label,
        "aria-orientation": "vertical",
        "data-tabs": "",
      },
      items.map((item, at) => {
        const on = at === current;
        const key = keyOfTab(at);
        const known = item.count !== undefined && item.count !== null;
        return h(
          "button",
          {
            key: item.id,
            ref: (/** @type {HTMLButtonElement | null} */ element) => {
              heads.current[at] = element;
            },
            class: cx("tab", item.opensGroup && at > 0 && "tab--group"),
            role: "tab",
            type: "button",
            id: tabId(at),
            "aria-selected": on ? "true" : "false",
            "aria-controls": on ? `${tabId(at)}-panel` : undefined,
            "aria-keyshortcuts": key ?? undefined,
            tabIndex: on ? 0 : -1,
            onClick: () => select(at),
            onKeyDown,
          },
          h(
            "span",
            { class: "tab__head" },
            h(
              "span",
              { class: "tab__label" },
              key ? h("span", { class: "tab__key", "aria-hidden": "true" }, key) : null,
              item.label,
            ),
            known ? h("span", { class: "tab__count" }, fmt.count(item.count)) : null,
          ),
          item.detail
            ? h(
                "span",
                { class: cx("tab__detail", item.tone && `tab__detail--${item.tone}`) },
                item.detail,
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
