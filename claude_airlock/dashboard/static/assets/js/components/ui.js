// The dashboard's primitives: one of each, used by every page.

import { h } from "preact";
import { useEffect, useId, useState } from "preact/hooks";
import { cx } from "../dom.js";
import * as fmt from "../format.js";
import { Icon } from "../icons.js";
import { useHeldPages } from "./pager.js";
import { copySaying } from "./toasts.js";

/** @import { ComponentChildren, RefObject } from "preact" */
/** @import { ConversationRef, RunStatus } from "../types" */

/** @typedef {"good" | "neutral" | "serious" | "warning" | "critical" | "accent"} Tone */

// What a run's status is shown as: a status colour, always with its
// glyph and its word
const STATUS = {
  running: { tone: "good", label: "running", glyph: "●" },
  ended: { tone: "neutral", label: "ended", glyph: "○" },
  "cut-short": { tone: "serious", label: "cut short", glyph: "×" },
  unknown: { tone: "warning", label: "unknown", glyph: "?" },
};

// How long a copy button says what became of the copy
const COPIED_MS = 1400;

/**
 * What a problem says, for a reader
 * @param {unknown} problem
 */
export function said(problem) {
  return problem instanceof Error ? problem.message : String(problem);
}

/**
 * A run's status. short: the glyph alone on the screen, its word still
 * read out, for a column that says what the glyphs are. live: a running
 * one pulses.
 * @param {{ name: RunStatus, live?: boolean, short?: boolean }} props
 */
export function Status({ name, live = true, short = false }) {
  const shown = STATUS[name] ?? STATUS.unknown;
  return h(
    "span",
    {
      class: cx("st", `st--${shown.tone}`, live && name === "running" && "st--live"),
      title: short ? shown.label : undefined,
    },
    h("span", { class: "st__glyph", "aria-hidden": "true" }, shown.glyph),
    h("span", { class: short ? "visually-hidden" : "st__word" }, shown.label),
  );
}

/**
 * A short label of a fact, bordered: neutral unless its tone says
 * @param {{ tone?: Tone, title?: string, children?: ComponentChildren }} props
 */
export function Tag({ tone = "neutral", title, children }) {
  return h("span", { class: cx("tag", `tag--${tone}`), title }, children);
}

// What a conversation no page opens says of itself, in a word and why
export const TRACE_ALONE = {
  word: "--trace alone",
  why: "it has no page, claude-airlock --trace shows it",
};

/**
 * The mark of a conversation no page opens, none of one that opens
 * @param {{ conversation: Pick<ConversationRef, "opens"> }} props
 */
export function TraceAlone({ conversation }) {
  if (conversation.opens !== false) return null;
  return h(Tag, { title: TRACE_ALONE.why }, TRACE_ALONE.word);
}

/**
 * The chevron that opens a row of a list on all it holds, under it, and
 * closes it again, turned down while it is open: o does it from the
 * keyboard (see app.js), and a click anywhere on a row that leads nowhere
 * (see onRow). label: what the row is, read out with whether it is open.
 * @param {{ open: boolean, onToggle: () => void, label?: string }} props
 */
export function RowToggle({ open, onToggle, label = "details" }) {
  return h(
    "button",
    {
      class: "row-toggle",
      type: "button",
      "aria-expanded": String(open),
      "aria-label": label,
      title: open ? "show less" : "show all of it",
      "data-toggle": "",
      onClick: onToggle,
    },
    h(Icon, { name: "chevron", className: "chevron" }),
  );
}

/**
 * The button under a list cut to its first few, that shows all of it, or
 * that few again
 * @param {{ all: boolean, first: number, total: number, onToggle: () => void, className?: string }} props
 */
export function ShowAll({ all, first, total, onToggle, className }) {
  return h(
    "button",
    {
      type: "button",
      class: cx("btn btn--sm", className),
      "aria-expanded": String(all),
      onClick: onToggle,
    },
    all ? `show the first ${fmt.count(first)}` : `show all ${fmt.count(total)}`,
  );
}

/**
 * @typedef {object} FirstShown
 * @property {RefObject<HTMLElement>} list What holds the list, see
 *   useHeldPages
 * @property {number} from The first of the items shown
 * @property {number} most How many of them are shown
 * @property {ComponentChildren} more The button that shows all of them or
 *   that few again (see ShowAll), and the pages to turn to of all of them,
 *   none where there are no more than first
 * @property {() => void} reset Back to the first page of all of them
 */

// How many past the first few are shown with them: a button that shows
// so few more would take the room they do
const SPARED = 2;

/**
 * A list of total items shown by its first few at first, then all of
 * them a page at a time (see useHeldPages)
 * @param {number} total
 * @param {number} first
 * @param {string} [className] Of the button
 * @returns {FirstShown}
 */
export function useFirst(total, first, className) {
  const [all, setAll] = useState(false);
  const pages = useHeldPages(total);
  const { list, reset } = pages;
  if (total <= first + SPARED) return { list, from: 0, most: total, more: null, reset };
  const onToggle = () => {
    setAll(!all);
    reset();
  };
  const button = h(ShowAll, { all, first, total, onToggle, className });
  if (!all) return { list, from: 0, most: first, more: button, reset };
  return {
    list,
    from: pages.from,
    most: pages.most,
    more: h("div", { class: "paged__foot" }, button, pages.pager),
    reset,
  };
}

/**
 * Which rows of a list are open, by their keys: a key stays open as the
 * list is read again, sorted or filtered, its row with it. first: the
 * keys open at first, openAll: what opens more of them.
 * @param {readonly string[]} [first]
 */
export function useOpenRows(first = []) {
  const [open, setOpen] = useState(() => /** @type {ReadonlySet<string>} */ (new Set(first)));
  /** @param {string} key */
  const toggle = (key) =>
    setOpen((was) => {
      const now = new Set(was);
      if (!now.delete(key)) now.add(key);
      return now;
    });
  /** @param {readonly string[]} keys */
  const openAll = (keys) => setOpen((was) => new Set([...was, ...keys]));
  return { open, toggle, openAll };
}

/**
 * A box of the page with a title bar, as a pane of tmux: its title, how
 * many it holds, what acts on it, then its body. flush: a body without
 * padding, for a table or a list that reaches the edges. bare: a title
 * alone over what draws boxes of its own, with none around them. label:
 * what a box without a title is read out as. folded: a box shown by its
 * title bar alone at first, which opens it, for what is seldom looked
 * at, and false for one open at first that folds, onFold told each time.
 * level: that of its title's heading, 2 unless it is within another box.
 * @param {{ title?: string, count?: ComponentChildren, actions?: ComponentChildren, className?: string, flush?: boolean, bare?: boolean, label?: string, folded?: boolean, onFold?: (open: boolean) => void, level?: 2 | 3, id?: string, children?: ComponentChildren }} props
 */
export function Panel({
  title,
  count,
  actions,
  className,
  flush = false,
  bare = false,
  label,
  folded,
  onFold,
  level = 2,
  id,
  children,
}) {
  const titleId = useId();
  const bodyId = useId();
  const folds = folded !== undefined && Boolean(title);
  const [open, setOpen] = useState(!folded);
  const counted =
    count !== undefined && count !== null
      ? h("span", { class: "panel__count" }, typeof count === "number" ? fmt.count(count) : count)
      : null;
  return h(
    "section",
    {
      class: cx("panel", folds && !open && "panel--folded", bare && "panel--bare", className),
      id,
      "aria-labelledby": title ? titleId : undefined,
      "aria-label": title ? undefined : label,
    },
    title
      ? h(
          "header",
          { class: "panel__head" },
          h(
            `h${level}`,
            { class: "panel__title", id: titleId },
            folds
              ? h(
                  "button",
                  {
                    class: "panel__fold",
                    type: "button",
                    "data-label": title,
                    "aria-expanded": String(open),
                    "aria-controls": bodyId,
                    onClick: () => {
                      setOpen(!open);
                      onFold?.(!open);
                    },
                  },
                  h(Icon, { name: "chevron", className: "chevron" }),
                  title,
                  counted,
                )
              : [title, counted],
          ),
          actions && (open || !folds) ? h("div", { class: "panel__actions" }, actions) : null,
        )
      : null,
    h(
      "div",
      {
        class: cx("panel__body", flush && "panel__body--flush"),
        id: bodyId,
        hidden: folds && !open,
      },
      folds && !open ? null : children,
    ),
  );
}

/**
 * A box of a list or a table among others in a panel, lighter than a
 * Panel: its title, how many it lists, what acts on it at the end of its
 * title, then what it holds, or what it says with nothing. listed: how
 * many it lists, said where there are any, of all there are where it
 * lists fewer (see listedCount). count: what is said in their place,
 * where how many is not of what it lists. level: that of its title's
 * heading, 3 unless within a box of level 3. tone: that of its border,
 * where what it holds went wrong.
 * @param {{ title: string, listed?: number, all?: number, count?: ComponentChildren, level?: 3 | 4, tone?: Tone | null, className?: string, actions?: ComponentChildren, empty?: string, children?: ComponentChildren }} props
 */
export function Box({
  title,
  listed,
  all,
  count,
  level = 3,
  tone,
  className,
  actions,
  empty = "none",
  children,
}) {
  const counted = count ?? (listed ? fmt.listedCount(listed, all) : null);
  const said = [title, counted ? h("span", { class: "box__count" }, counted) : null];
  const held = Array.isArray(children) ? children.some(Boolean) : Boolean(children);
  return h(
    "section",
    { class: cx("box", tone && `box--${tone}`, className) },
    h(
      `h${level}`,
      { class: cx("box__title", Boolean(actions) && "box__title--linked") },
      actions ? [h("span", null, said), actions] : said,
    ),
    held ? children : h("p", { class: "text-quiet" }, empty),
  );
}

/**
 * A figure of a row of them. reading: one the server is still making,
 * the cursor in place of a value that would say nothing yet, such as a 0
 * that is only nothing read. href: where a click on it leads, to what
 * makes it up.
 * @typedef {{ label: string, value?: string, detail?: string | null, tone?: Tone | null, reading?: boolean, href?: string | null, title?: string }} Stat
 */

/**
 * Figures in a row, each a label over its value and what it is out of
 * @param {{ items: readonly (Stat | null)[], label?: string }} props
 */
export function Stats({ items, label }) {
  return h(
    "dl",
    { class: "stats", "aria-label": label },
    items.map((item) => {
      if (!item) return null;
      const { label: name, value, detail, tone, reading = false, href, title } = item;
      const said = [value, detail ? h("span", { class: "stat__detail" }, detail) : null];
      return h(
        "div",
        { class: cx("stat", tone && !reading && `stat--${tone}`) },
        h("dt", { class: "stat__label" }, name),
        reading
          ? h(
              "dd",
              { class: "stat__value", "aria-busy": "true" },
              h("span", { class: "visually-hidden" }, "reading"),
              h(Scanner, null),
            )
          : h(
              "dd",
              { class: "stat__value", title: detail ? `${value} ${detail}` : undefined },
              href ? h("a", { class: "stat__link", href, title }, said) : said,
            ),
      );
    }),
  );
}

/**
 * A ratio against its limit, as top draws one: a bar of cells whose fill
 * carries severity, and the figures after it. share: whether the share of
 * the limit is said, where the values do not read as one already.
 * @param {{ label: string, used: number | null | undefined, limit: number | null | undefined, format?: (value: number) => string, share?: boolean, wide?: boolean }} props
 */
export function Meter({
  label,
  used,
  limit,
  format = fmt.count,
  share: sayShare = true,
  wide = false,
}) {
  const known = fmt.isNumber(used) && fmt.isNumber(limit) && limit > 0;
  const share = known ? Math.min(1, used / limit) : 0;
  const tone = share >= 0.9 ? "critical" : share >= 0.75 ? "warning" : "accent";
  const value = known
    ? `${format(used)}/${format(limit)}`
    : fmt.isNumber(used)
      ? `${format(used)}, no limit`
      : "not recorded";
  const text = known && sayShare ? `${fmt.percent(share * 100)} ${value}` : value;
  return h(
    "span",
    {
      class: cx("hbar", `hbar--${tone}`, wide && "hbar--wide"),
      role: "meter",
      "aria-label": label,
      "aria-valuemin": "0",
      "aria-valuemax": known ? String(limit) : "100",
      "aria-valuenow": known ? String(used) : "0",
      "aria-valuetext": text,
    },
    h("span", {
      class: "hbar__track",
      style: { "--share": String(share) },
      "aria-hidden": "true",
    }),
    h("span", { class: "hbar__text" }, text),
  );
}

const SPARK_WIDTH = 72;
const SPARK_HEIGHT = 16;

/**
 * A sparkline of the latest values, the last one marked
 * @param {{ values: readonly (number | null)[], label?: string, max?: number }} props
 */
export function Sparkline({ values, label, max }) {
  const points = values.filter(fmt.isNumber);
  const width = SPARK_WIDTH;
  const height = SPARK_HEIGHT;
  const latest = points.at(-1);
  const svg = {
    class: "spark",
    viewBox: `0 0 ${width} ${height}`,
    preserveAspectRatio: "none",
    role: "img",
    "aria-label": label
      ? `${label}: ${latest === undefined ? "no samples yet" : fmt.count(latest)}`
      : "trend",
  };
  if (points.length < 2) {
    return h(
      "svg",
      svg,
      h("line", { class: "spark__base", x1: 0, x2: width, y1: height - 0.5, y2: height - 0.5 }),
    );
  }
  const top = Math.max(max ?? 0, ...points) || 1;
  const step = width / (points.length - 1);
  /** @param {number} value */
  const y = (value) => height - 1 - (value / top) * (height - 3);
  const line = points
    .map((value, at) => `${at === 0 ? "M" : "L"}${(at * step).toFixed(1)},${y(value).toFixed(1)}`)
    .join("");
  return h(
    "svg",
    svg,
    h("path", { class: "spark__area", d: `${line}L${width},${height}L0,${height}Z` }),
    h("path", { class: "spark__line", d: line }),
  );
}

/**
 * A switch: a button shown pressed while what it turns on is, which its
 * key turns too where it has one, said in its title
 * @param {{ on: boolean, label: string, title: string, keys?: string, onSwitch: () => void }} props
 */
export function Switch({ on, label, title, keys, onSwitch }) {
  return h(
    "button",
    {
      class: "btn btn--sm",
      type: "button",
      "aria-pressed": String(on),
      "aria-keyshortcuts": keys,
      title: keys ? `${title} (${keys})` : title,
      onClick: onSwitch,
    },
    label,
  );
}

/**
 * The lines added and removed in something changed, nothing of none
 * @param {{ file: { added: number, removed: number } }} props
 */
export function LinesChanged({ file: { added, removed } }) {
  return h(
    "span",
    { class: "lines-changed" },
    added ? h("span", { class: "text-good" }, `+${fmt.count(added)}`) : null,
    removed ? h("span", { class: "text-critical" }, `-${fmt.count(removed)}`) : null,
  );
}

/**
 * A button that copies a text, and says for a moment whether it could
 * @param {{ text: string, label?: string }} props
 */
export function CopyButton({ text, label = "Copy" }) {
  const [copied, setCopied] = useState(/** @type {boolean | null} */ (null));
  useEffect(() => {
    if (copied === null) return undefined;
    const timer = setTimeout(() => setCopied(null), COPIED_MS);
    return () => clearTimeout(timer);
  }, [copied]);
  /** @param {MouseEvent} event */
  const copy = async (event) => {
    event.stopPropagation();
    event.preventDefault();
    setCopied(await copySaying(text));
  };
  return h(
    "button",
    {
      class: cx("btn btn--icon copy", copied === true && "copy--done"),
      type: "button",
      title: label,
      "aria-label": label,
      onClick: copy,
    },
    h(Icon, { name: copied === null ? "copy" : copied ? "check" : "xCircle" }),
  );
}

/**
 * A command to run in a terminal, with a button that copies it
 * @param {{ text: string }} props
 */
export function Command({ text }) {
  return h(
    "div",
    { class: "cmd" },
    h("span", { class: "cmd__prompt", "aria-hidden": "true" }, "$"),
    h("code", { class: "cmd__text" }, text),
    h(CopyButton, { text, label: "Copy the command" }),
  );
}

/**
 * What a place says when it holds nothing: one line, and a hint after it
 * @param {{ text: string, hint?: string | null }} props
 */
export function Empty({ text, hint }) {
  return h(
    "div",
    { class: "empty" },
    h("p", { class: "empty__text" }, text),
    hint ? h("p", { class: "empty__hint" }, hint) : null,
  );
}

/**
 * What went wrong, and a button to try again where it can be
 * @param {{ problem: unknown, retry?: () => void }} props
 */
export function ErrorState({ problem, retry }) {
  return h(
    "div",
    { class: "empty empty--error", role: "alert" },
    h(
      "p",
      { class: "empty__text" },
      h("span", { class: "empty__label" }, "error"),
      " ",
      said(problem),
    ),
    retry ? h("button", { class: "btn", type: "button", onClick: retry }, "retry") : null,
  );
}

/**
 * What is still being read: a run of cells sweeping along a track of
 * them, the cells of a meter (see Meter). Where how much of it is done is
 * known, the track is filled as far as that instead. What it is of is
 * said by the text beside it.
 * @param {{ done?: number, of?: number }} props
 */
export function Scanner({ done, of }) {
  const known = fmt.isNumber(done) && fmt.isNumber(of) && of > 0;
  return h("span", {
    class: cx("scanner", known && "scanner--known"),
    style: known ? { "--scan-share": String(Math.max(0, Math.min(1, done / of))) } : undefined,
    "aria-hidden": "true",
  });
}

/** @param {{ label?: string }} props */
export function Loading({ label = "loading" }) {
  return h(
    "p",
    { class: "loading", role: "status", "aria-live": "polite" },
    label,
    h(Scanner, null),
  );
}

/**
 * A list of facts, a term and its value each
 * @param {{ rows: readonly ([string, ComponentChildren] | null)[] }} props
 */
export function Facts({ rows }) {
  return h(
    "dl",
    { class: "facts" },
    rows.map((row) =>
      row
        ? h(
            "div",
            { class: "facts__row" },
            h("dt", { class: "facts__term" }, row[0]),
            h("dd", { class: "facts__value" }, row[1]),
          )
        : null,
    ),
  );
}

/**
 * The head of a page: where it is, as a path of links (the last of them
 * where it is, without one), none for a page the bar at the top leads to,
 * for the titles of those to stand at one place, then its title, what it
 * is in a word, and a line of what is known of it
 * @param {{ crumbs?: readonly [string, string | null][], title: string, status?: ComponentChildren, meta?: ComponentChildren, actions?: ComponentChildren }} props
 */
export function PageHeader({ crumbs = [], title, status, meta, actions }) {
  return h(
    "header",
    { class: "head" },
    crumbs.length
      ? h(
          "nav",
          { class: "crumbs", "aria-label": "Breadcrumb" },
          h(
            "ol",
            null,
            crumbs.map(([label, href]) =>
              h(
                "li",
                { class: "crumbs__item" },
                href ? h("a", { href }, label) : h("span", { "aria-current": "page" }, label),
              ),
            ),
          ),
        )
      : null,
    h(
      "div",
      { class: "head__main" },
      h("h1", { class: "head__title" }, title),
      status || null,
      actions ? h("div", { class: "head__actions" }, actions) : null,
    ),
    meta ? h("div", { class: "head__meta" }, meta) : null,
  );
}

/**
 * A path with its directories quieter than its name
 * @param {{ path: string }} props
 */
export function PathSaid({ path }) {
  const at = path.lastIndexOf("/") + 1;
  return h(
    "span",
    { class: "path-said" },
    at ? h("span", { class: "path-said__dir" }, path.slice(0, at)) : null,
    path.slice(at),
  );
}

/**
 * Keys as they are pressed, one after the other
 * @param {{ keys: readonly string[] }} props
 */
export function Keys({ keys }) {
  return h(
    "span",
    { class: "keys" },
    keys.map((one) => h("kbd", { class: "kbd" }, one)),
  );
}
