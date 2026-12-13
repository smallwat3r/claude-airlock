// Tabs, as the ARIA pattern has them: arrows move between them, the panel
// follows the selection. cards: each tab a card that says what its panel
// holds, an item's detail under its label and count, in its tone, those
// that open a group of them set apart from those before. pinned:
// the tabs stay under the bar at the top as the page scrolls past them, on
// one line, and the keys 1 to 9 and 0 choose them (see pressTab).

import { h } from "preact";
import { useEffect, useId, useLayoutEffect, useRef, useState } from "preact/hooks";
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

// The keys that move between the tabs, by how far
const MOVES = { ArrowRight: 1, ArrowLeft: -1 };
// The keys that choose a pinned tab, the first tab's first
export const TAB_KEYS = /** @type {const} */ (["1", "2", "3", "4", "5", "6", "7", "8", "9", "0"]);
// How far down the window pinned tabs a key chose may be without being
// brought up to the top, of its height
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
 * Choose the pinned tab of a page a key names, see pressTabAt. Whether
 * the page has such a tab.
 * @param {ParentNode} page
 * @param {string} key
 */
export const pressTab = (page, key) => pressTabAt(page, tabOfKey(key));

/**
 * Choose the pinned tab of a page at a place, the first at 0, as a click
 * on it would, focused, and the tabs brought up to the top where they are
 * far down the page. Whether the page has such a tab.
 * @param {ParentNode} page
 * @param {number} at
 */
export function pressTabAt(page, at) {
  if (at < 0) return false;
  const list = page.querySelector("[data-pinned-tabs]");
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
 * Whether pinned tabs stay at the top, as the mark at their place goes
 * past the bar there, see Tabs, and how much shorter than their cards
 * they are then, for the panel under them to stay where it was
 * @param {boolean} pinned
 */
function useStuck(pinned) {
  const mark = useRef(/** @type {HTMLDivElement | null} */ (null));
  const list = useRef(/** @type {HTMLDivElement | null} */ (null));
  const [stuck, setStuck] = useState(false);
  const [spare, setSpare] = useState(0);
  // The height of the cards, as they last were before they stuck
  const full = useRef(0);
  const isStuck = useRef(false);
  useEffect(() => {
    const element = mark.current;
    if (!pinned || !element || typeof IntersectionObserver === "undefined") return undefined;
    const observer = new IntersectionObserver(([entry]) => {
      if (!entry) return;
      const past =
        !entry.isIntersecting && entry.boundingClientRect.top < (entry.rootBounds?.top ?? 0);
      if (past && !isStuck.current && list.current) full.current = list.current.offsetHeight;
      isStuck.current = past;
      setStuck(past);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [pinned]);
  useLayoutEffect(() => {
    const height = list.current?.offsetHeight ?? 0;
    setSpare(stuck ? Math.max(0, full.current - height) : 0);
  }, [stuck]);
  return { mark, list, stuck, spare, isStuck };
}

/**
 * The tab named initial is selected at first, the first without one.
 * onSelect(id): told of each tab the reader chooses, the first as none.
 * @param {{ items: readonly TabItem[], label: string, cards?: boolean, pinned?: boolean, initial?: string, onSelect?: (id: string) => void }} props
 */
export function Tabs({ items, label, cards = false, pinned = false, initial, onSelect }) {
  const base = useId();
  const [current, setCurrent] = useState(() => tabAt(items, initial));
  // The tabs of panels kept, once shown
  const [shown, setShown] = useState(() => new Set([items[current]?.id]));
  const heads = useRef(/** @type {(HTMLButtonElement | null)[]} */ ([]));
  const root = useRef(/** @type {HTMLDivElement | null} */ (null));
  const { mark, list, stuck, spare, isStuck } = useStuck(pinned);
  // Where the page was in each kept panel left while the tabs stuck,
  // whether a tab chosen is still to be scrolled to, and whether to the
  // top of its panel, as one chosen while they stuck is
  const scrolls = useRef(/** @type {Map<string, number>} */ (new Map()));
  const moved = useRef(false);
  const upTop = useRef(false);
  const tabId = (/** @type {number} */ at) => `${base}-tab-${at}`;

  /**
   * @param {number} at
   * @param {boolean} [focus]
   */
  const select = (at, focus = false) => {
    const item = items[at];
    if (!item) return;
    const left = items[current];
    if (at !== current) {
      // Where the reader was in a kept panel, if past its top
      if (left?.keep && isStuck.current) scrolls.current.set(left.id, window.scrollY);
      else if (left) scrolls.current.delete(left.id);
      moved.current = true;
      upTop.current = isStuck.current;
    }
    setCurrent(at);
    if (onSelect) onSelect(at === 0 ? "" : item.id);
    if (item.keep && !shown.has(item.id)) setShown(new Set([...shown, item.id]));
    if (focus) heads.current[at]?.focus({ preventScroll: isStuck.current });
  };

  // A kept panel opens where the reader left it, past its top, and
  // another tab chosen while the tabs stuck at the top of its panel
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

  /** @param {TabItem} item */
  const counted = (item) => {
    const known = item.count !== undefined && item.count !== null;
    // A card keeps the line of its count, empty, for its label to stand
    // where those of the others do
    return h(
      "span",
      { class: cx("tab__count", !known && "tab__count--none"), hidden: !known && !cards },
      known ? fmt.count(item.count) : cards ? "\u00a0" : "",
    );
  };

  /**
   * The label of a tab, after its key where it has one, and of a pinned
   * one a mark in its tone, for what its detail says to show on one line
   * @param {TabItem} item
   * @param {number} at
   */
  const labelled = (item, at) => {
    const key = pinned ? keyOfTab(at) : null;
    return [
      h(
        "span",
        { class: "tab__label" },
        key ? h("span", { class: "tab__key", "aria-hidden": "true" }, key) : null,
        item.label,
      ),
      counted(item),
      pinned && item.tone
        ? h("span", { class: `tab__mark tab__mark--${item.tone}`, "aria-hidden": "true" }, "!")
        : null,
    ];
  };

  return h(
    "div",
    { class: "tabs-root", ref: root },
    pinned ? h("div", { class: "tabs__mark", ref: mark, "aria-hidden": "true" }) : null,
    h(
      "div",
      {
        ref: list,
        class: cx("tabs", cards && "tabs--cards", pinned && "tabs--pinned", stuck && "tabs--stuck"),
        role: "tablist",
        "aria-label": label,
        "data-pinned-tabs": pinned ? "" : undefined,
      },
      items.map((item, at) => {
        const on = at === current;
        const key = pinned ? keyOfTab(at) : null;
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
          cards ? h("span", { class: "tab__head" }, labelled(item, at)) : labelled(item, at),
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
    // What the tabs lost of their height as they stuck, for the panel
    // not to move up under the reader
    spare ? h("div", { class: "tabs__spare", style: { height: `${spare}px` } }) : null,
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
